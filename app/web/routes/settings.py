from fastapi import APIRouter, Request, Depends, Form, status
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path

from app.config import settings
from app.database import get_db
from app.web.auth import require_admin
from app.bot.bot_instance import bot
from app.services.currency import (
    get_setting_value,
    set_setting_value,
    get_pricing_config,
    fetch_live_usd_rate,
    update_all_product_prices
)
from app.services.reporting import get_supergroup_config, ensure_supergroup_topics

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

@router.get("/settings", response_class=HTMLResponse)
async def settings_view(
    request: Request,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    usd_rate, margin_percent, fixed_fee = await get_pricing_config(db)
    sg_conf = await get_supergroup_config(db)
    daily_hour = await get_setting_value(db, "daily_hour", str(settings.DAILY_UPDATE_HOUR))
    admin_ids_str = await get_setting_value(db, "admin_ids", settings.ADMIN_IDS_RAW)

    return templates.TemplateResponse(
        request=request,
        name="settings.html",
        context={
            "active_page": "settings",
            "usd_rate": usd_rate,
            "margin_percent": margin_percent,
            "fixed_fee": fixed_fee,
            "daily_hour": daily_hour,
            "supergroup_id": sg_conf["supergroup_id"],
            "topic_orders_id": sg_conf["topic_orders_id"],
            "topic_receipts_id": sg_conf["topic_receipts_id"],
            "topic_inventory_id": sg_conf["topic_inventory_id"],
            "topic_active_orders_id": sg_conf.get("topic_active_orders_id", 0),
            "topic_backups_id": sg_conf.get("topic_backups_id", 0),
            "admin_ids_str": admin_ids_str,
        }
    )

@router.post("/settings/pricing")
async def update_pricing_settings(
    usd_rate: float = Form(...),
    margin_percent: float = Form(...),
    fixed_fee: float = Form(...),
    daily_hour: int = Form(9),
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    await set_setting_value(db, "usd_rate", str(usd_rate), "Dollar rate in Tomans")
    await set_setting_value(db, "margin_percent", str(margin_percent), "Profit margin percentage")
    await set_setting_value(db, "fixed_fee", str(fixed_fee), "Fixed fee in Tomans")
    await set_setting_value(db, "daily_hour", str(daily_hour), "Daily morning update hour")

    # Recalculate products immediately
    await update_all_product_prices(db, new_rate=usd_rate)

    return RedirectResponse("/admin/settings", status_code=status.HTTP_302_FOUND)

@router.post("/settings/supergroup")
async def update_supergroup_settings(
    supergroup_id: str = Form("0"),
    topic_orders_id: int = Form(0),
    topic_receipts_id: int = Form(0),
    topic_inventory_id: int = Form(0),
    topic_active_orders_id: int = Form(0),
    topic_backups_id: int = Form(0),
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    await set_setting_value(db, "supergroup_id", supergroup_id.strip(), "Supergroup chat ID")
    await set_setting_value(db, "topic_orders_id", str(topic_orders_id), "Topic for Orders & Reports")
    await set_setting_value(db, "topic_receipts_id", str(topic_receipts_id), "Topic for Payment Receipts")
    await set_setting_value(db, "topic_inventory_id", str(topic_inventory_id), "Topic for Inventory Alerts")
    await set_setting_value(db, "topic_active_orders_id", str(topic_active_orders_id), "Topic for Active Orders & Fulfillment")
    await set_setting_value(db, "topic_backups_id", str(topic_backups_id), "Topic for Database Backups")

    return RedirectResponse("/admin/settings", status_code=status.HTTP_302_FOUND)

@router.post("/settings/admins")
async def update_admin_settings(
    admin_ids: str = Form(...),
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    await set_setting_value(db, "admin_ids", admin_ids.strip(), "Admin Telegram IDs list")
    # Update in memory
    settings.ADMIN_IDS = admin_ids.strip()
    return RedirectResponse("/admin/settings", status_code=status.HTTP_302_FOUND)

@router.post("/api/update-rates")
async def api_trigger_update_rates(
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    rate = await fetch_live_usd_rate()
    if not rate:
        # Fall back to current setting
        usd_rate, _, _ = await get_pricing_config(db)
        rate = usd_rate

    count = await update_all_product_prices(db, new_rate=rate)
    return JSONResponse({
        "success": True,
        "rate": rate,
        "updated_count": count
    })

@router.post("/api/create-topics")
async def api_trigger_create_topics(
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    conf = await ensure_supergroup_topics(bot, db)
    return JSONResponse({
        "success": True,
        "topics": conf
    })

@router.post("/api/backup")
async def api_trigger_backup(
    admin: str = Depends(require_admin),
):
    try:
        from app.services.backup import send_daily_backup_to_telegram
        await send_daily_backup_to_telegram(bot)
        return JSONResponse({"success": True})
    except Exception as e:
        return JSONResponse({"success": False, "detail": str(e)}, status_code=500)
