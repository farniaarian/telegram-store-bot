import asyncio
import logging
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Request, Depends, Form, status
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy import desc, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.bot.bot_instance import bot
from app.models.admin_user import AdminUser
from app.models.product import Product
from app.web.auth import require_permission
from app.config import settings
from app.services.channel import (
    get_channel_config,
    set_channel_config,
    test_channel_access,
    send_product_to_channel,
    format_channel_product_post,
    verify_product_channel_post,
    verify_all_channel_posts,
)

logger = logging.getLogger("store_bot.routes.channel")
router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@router.get("/channel", response_class=HTMLResponse)
async def channel_settings_page(
    request: Request,
    admin: AdminUser = Depends(require_permission("channel")),
    db: AsyncSession = Depends(get_db),
):
    """
    Telegram Channel Catalog & Showcase Management page.
    Accessible to both Developer and Store Manager.
    """
    conf = await get_channel_config(db)

    # If bot_username is empty in settings, attempt to auto-detect
    if not conf["bot_username"]:
        try:
            bot_info = await bot.get_me()
            conf["bot_username"] = bot_info.username or ""
        except Exception:
            pass

    # Fetch all products for manual publishing table without artificial limits
    prods_res = await db.execute(
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .order_by(desc(Product.id))
    )
    products = prods_res.scalars().all()

    # Accurate counts calculated directly across the entire database
    total_active_res = await db.execute(
        select(func.count(Product.id)).where(Product.is_active.is_(True))
    )
    total_active = total_active_res.scalar() or 0

    posted_res = await db.execute(
        select(func.count(Product.id)).where(
            Product.is_active.is_(True), Product.is_channel_posted.is_(True)
        )
    )
    posted_count = posted_res.scalar() or 0
    unposted_count = max(0, total_active - posted_count)

    # Generate sample preview post using the first product or a placeholder
    sample_preview = ""
    sample_url = ""
    if products:
        sample_p = products[0]
        sample_preview, _, sample_url = format_channel_product_post(
            product=sample_p,
            bot_username=conf["bot_username"],
            app_short_name=conf["app_short_name"],
            webapp_url=settings.clean_webapp_url,
        )

    return templates.TemplateResponse(
        request=request,
        name="channel.html",
        context={
            "active_page": "channel",
            "current_admin": admin,
            "conf": conf,
            "products": products,
            "total_active": total_active,
            "posted_count": posted_count,
            "unposted_count": unposted_count,
            "sample_preview": sample_preview,
            "sample_url": sample_url,
            "webapp_url": settings.clean_webapp_url,
            "msg": request.query_params.get("msg"),
            "error": request.query_params.get("error"),
        },
    )


@router.post("/channel/settings")
async def save_channel_settings(
    channel_id: str = Form(...),
    auto_post: Optional[str] = Form(None),
    bot_username: str = Form(""),
    app_short_name: str = Form("app"),
    admin: AdminUser = Depends(require_permission("channel")),
    db: AsyncSession = Depends(get_db),
):
    """Save Telegram Channel configuration into AppSetting."""
    is_auto = bool(auto_post)
    await set_channel_config(
        session=db,
        channel_id=channel_id.strip(),
        auto_post=is_auto,
        bot_username=bot_username.strip(),
        app_short_name=app_short_name.strip() or "app",
    )

    return RedirectResponse(
        url="/admin/channel?msg=Channel+settings+saved+successfully.",
        status_code=status.HTTP_302_FOUND,
    )


@router.post("/channel/test")
async def test_channel_connection(
    channel_id: str = Form(...),
    admin: AdminUser = Depends(require_permission("channel")),
):
    """AJAX endpoint to test bot admin rights in target channel."""
    result = await test_channel_access(bot=bot, channel_id=channel_id)
    return JSONResponse(result)


@router.post("/channel/post/{product_id}")
async def post_single_product_to_channel(
    product_id: int,
    request: Request,
    admin: AdminUser = Depends(require_permission("channel")),
    db: AsyncSession = Depends(get_db),
):
    """Publish an individual product to the connected Telegram channel."""
    result = await send_product_to_channel(bot=bot, session=db, product_id=product_id)

    # If requested via AJAX
    if request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest" or "application/json" in request.headers.get("accept", ""):
        return JSONResponse(result)

    if result.get("success"):
        return RedirectResponse(
            url="/admin/channel?msg=Product+successfully+published+to+channel.",
            status_code=status.HTTP_302_FOUND,
        )
    else:
        err = result.get("error", "Error publishing product to channel.")
        return RedirectResponse(
            url=f"/admin/channel?error={err}", status_code=status.HTTP_302_FOUND
        )


@router.post("/channel/batch-post")
async def batch_post_active_products(
    force: Optional[bool] = Form(False),
    admin: AdminUser = Depends(require_permission("channel")),
    db: AsyncSession = Depends(get_db),
):
    """
    Publish unposted active products to the channel with rate limiting.
    Prevents duplicate publishing of already posted products.
    """
    query = select(Product.id).where(Product.is_active.is_(True))
    if not force:
        query = query.where(
            (Product.is_channel_posted.is_(False)) | (Product.is_channel_posted == None)
        )
    query = query.order_by(Product.id.asc())

    res = await db.execute(query)
    product_ids = res.scalars().all()

    if not product_ids:
        all_active_res = await db.execute(
            select(Product.id).where(Product.is_active.is_(True))
        )
        all_active_count = len(all_active_res.scalars().all())
        if all_active_count > 0:
            return JSONResponse(
                {
                    "success": False,
                    "already_all_posted": True,
                    "error": "All active products have already been published to the channel. No new products to post.",
                }
            )
        return JSONResponse(
            {"success": False, "error": "No active products found to publish."}
        )

    success_count = 0
    failed_count = 0

    for pid in product_ids:
        post_res = await send_product_to_channel(bot=bot, session=db, product_id=pid)
        if post_res.get("success"):
            success_count += 1
        else:
            failed_count += 1
        # Anti-flood sleep
        await asyncio.sleep(0.6)

    return JSONResponse(
        {
            "success": True,
            "total": len(product_ids),
            "success_count": success_count,
            "failed_count": failed_count,
            "message": f"{success_count} new products successfully published to the channel. (Failed: {failed_count})",
        }
    )


@router.post("/channel/verify/{product_id}")
async def verify_single_product_channel_status(
    product_id: int,
    admin: AdminUser = Depends(require_permission("channel")),
    db: AsyncSession = Depends(get_db),
):
    """Checks whether the product's Telegram message still exists or was deleted."""
    result = await verify_product_channel_post(
        bot=bot, session=db, product_id=product_id
    )
    return JSONResponse(result)


@router.post("/channel/verify-all")
async def verify_all_channel_status(
    admin: AdminUser = Depends(require_permission("channel")),
    db: AsyncSession = Depends(get_db),
):
    """Scans all channel posts and detects if any were deleted in Telegram."""
    result = await verify_all_channel_posts(bot=bot, session=db)
    return JSONResponse(result)
