import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import (
    APIRouter,
    Request,
    Depends,
    Form,
    Query,
    UploadFile,
    File,
    HTTPException,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, FileResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.web.auth import require_developer
from app.models.admin_user import AdminUser
from app.bot.bot_instance import bot
from app.services.currency import (
    get_setting_value,
    set_setting_value,
    get_extended_pricing_config,
    fetch_live_rate_by_currency,
    update_all_product_prices,
    get_pricing_breakdown,
)
from app.services.reporting import get_supergroup_config, ensure_supergroup_topics
from app.services.gamification import get_loyalty_config, set_loyalty_config

logger = logging.getLogger("store_bot.web.settings")

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


@router.get("/settings", response_class=HTMLResponse)
async def settings_view(
    request: Request,
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    pricing_conf = await get_extended_pricing_config(db)
    usd_rate = pricing_conf["usd_rate"]
    aed_rate = pricing_conf["aed_rate"]
    pricing_base_currency = pricing_conf["base_currency"]
    auto_update_enabled = pricing_conf["auto_update_enabled"]
    rate_change_threshold = pricing_conf["rate_change_threshold"]
    margin_percent = pricing_conf["margin_percent"]
    fixed_fee = pricing_conf["fixed_fee"]
    margin_mode = pricing_conf["margin_mode"]
    margin_scope = pricing_conf["margin_scope"]
    custom_usd_api_url = pricing_conf["custom_api_url"]

    sg_conf = await get_supergroup_config(db)
    daily_hour = await get_setting_value(
        db, "daily_hour", str(settings.DAILY_UPDATE_HOUR)
    )
    admin_ids_str = await get_setting_value(db, "admin_ids", settings.ADMIN_IDS)

    loyalty_conf = await get_loyalty_config(db)

    # Base price unit in sample breakdown (20 USD or 70 AED)
    sample_foreign_price = 70.0 if pricing_base_currency == "AED" else 20.0
    sample_breakdown = get_pricing_breakdown(
        usd_price=sample_foreign_price,
        dollar_rate=pricing_conf["effective_rate"],
        margin_percent=margin_percent,
        fixed_fee=fixed_fee,
        margin_mode=margin_mode,
    )

    store_name = await get_setting_value(db, "store_name", settings.STORE_NAME)
    store_desc = await get_setting_value(
        db, "store_description", settings.STORE_DESCRIPTION
    )
    store_phone = await get_setting_value(db, "store_phone", settings.STORE_PHONE)
    store_address = await get_setting_value(db, "store_address", settings.STORE_ADDRESS)
    storefront_domain = await get_setting_value(
        db, "storefront_domain", settings.STOREFRONT_DOMAIN
    )
    storefront_url = await get_setting_value(
        db, "storefront_url", settings.STOREFRONT_URL
    )

    return templates.TemplateResponse(
        request=request,
        name="settings.html",
        context={
            "active_page": "settings",
            "current_admin": admin,
            "usd_rate": usd_rate,
            "aed_rate": aed_rate,
            "pricing_base_currency": pricing_base_currency,
            "auto_update_enabled": auto_update_enabled,
            "rate_change_threshold": rate_change_threshold,
            "margin_percent": margin_percent,
            "fixed_fee": fixed_fee,
            "daily_hour": daily_hour,
            "margin_mode": margin_mode,
            "margin_scope": margin_scope,
            "custom_usd_api_url": custom_usd_api_url,
            "loyalty_conf": loyalty_conf,
            "sample_breakdown": sample_breakdown,
            "sample_foreign_price": sample_foreign_price,
            "supergroup_id": sg_conf["supergroup_id"],
            "topic_orders_id": sg_conf["topic_orders_id"],
            "topic_receipts_id": sg_conf["topic_receipts_id"],
            "topic_inventory_id": sg_conf["topic_inventory_id"],
            "topic_active_orders_id": sg_conf.get("topic_active_orders_id", 0),
            "topic_backups_id": sg_conf.get("topic_backups_id", 0),
            "topic_users_id": sg_conf.get("topic_users_id", 0),
            "admin_ids_str": admin_ids_str,
            "store_name": store_name,
            "store_desc": store_desc,
            "store_phone": store_phone,
            "store_address": store_address,
            "storefront_domain": storefront_domain,
            "storefront_url": storefront_url,
        },
    )


@router.post("/settings/pricing")
async def update_pricing_settings(
    usd_rate: float = Form(...),
    aed_rate: Optional[float] = Form(None),
    pricing_base_currency: str = Form("USD"),
    auto_update_enabled: Optional[str] = Form(None),
    rate_change_threshold: float = Form(0.0),
    margin_percent: float = Form(...),
    fixed_fee: float = Form(...),
    daily_hour: int = Form(9),
    margin_mode: str = Form("MARKUP"),
    margin_scope: str = Form("PER_PRODUCT"),
    custom_usd_api_url: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    base_curr = (
        pricing_base_currency.upper()
        if pricing_base_currency and pricing_base_currency.upper() in ("USD", "AED")
        else "USD"
    )
    is_auto = "true" if (auto_update_enabled in ["on", "true", "1", "yes"]) else "false"

    final_aed = (
        aed_rate
        if (aed_rate is not None and aed_rate > 0)
        else round(usd_rate / 3.6725, 1)
    )

    await set_setting_value(db, "usd_rate", str(usd_rate), "Dollar rate in Tomans")
    await set_setting_value(
        db, "aed_rate", str(final_aed), "Dirham (AED) rate in Tomans"
    )
    await set_setting_value(
        db, "pricing_base_currency", base_curr, "Base currency for pricing: USD or AED"
    )
    await set_setting_value(
        db, "auto_update_prices", is_auto, "Enable automated daily pricing updates"
    )
    await set_setting_value(
        db,
        "rate_change_threshold",
        str(max(0.0, rate_change_threshold)),
        "Rate change threshold in Tomans",
    )

    await set_setting_value(
        db, "margin_percent", str(margin_percent), "Profit margin percentage"
    )
    await set_setting_value(db, "fixed_fee", str(fixed_fee), "Fixed fee in Tomans")
    await set_setting_value(
        db, "daily_hour", str(daily_hour), "Daily morning update hour"
    )
    await set_setting_value(
        db, "margin_mode", margin_mode, "Calculation mode: MARKUP or MARGIN"
    )
    await set_setting_value(
        db, "margin_scope", margin_scope, "Margin scope: GLOBAL or PER_PRODUCT"
    )

    if custom_usd_api_url is not None:
        await set_setting_value(
            db,
            "custom_usd_api_url",
            custom_usd_api_url.strip(),
            "Custom USD/AED API URL",
        )

    # Recalculate products immediately with new rate, base currency, and settings (forced on manual save)
    active_rate = final_aed if base_curr == "AED" else usd_rate
    await update_all_product_prices(
        db, new_rate=active_rate, target_currency=base_curr, force=True
    )

    return RedirectResponse(
        "/admin/settings?success=pricing_saved", status_code=status.HTTP_302_FOUND
    )


@router.post("/settings/supergroup")
async def update_supergroup_settings(
    supergroup_id: str = Form("0"),
    topic_orders_id: int = Form(0),
    topic_receipts_id: int = Form(0),
    topic_inventory_id: int = Form(0),
    topic_active_orders_id: int = Form(0),
    topic_backups_id: int = Form(0),
    topic_users_id: int = Form(0),
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    await set_setting_value(
        db, "supergroup_id", supergroup_id.strip(), "Supergroup chat ID"
    )
    await set_setting_value(
        db, "topic_orders_id", str(topic_orders_id), "Topic for Orders & Reports"
    )
    await set_setting_value(
        db, "topic_receipts_id", str(topic_receipts_id), "Topic for Payment Receipts"
    )
    await set_setting_value(
        db, "topic_inventory_id", str(topic_inventory_id), "Topic for Inventory Alerts"
    )
    await set_setting_value(
        db,
        "topic_active_orders_id",
        str(topic_active_orders_id),
        "Topic for Active Orders & Fulfillment",
    )
    await set_setting_value(
        db, "topic_backups_id", str(topic_backups_id), "Topic for Database Backups"
    )
    await set_setting_value(
        db, "topic_users_id", str(topic_users_id), "Topic for New Users & Management"
    )

    return RedirectResponse("/admin/settings", status_code=status.HTTP_302_FOUND)


@router.post("/settings/admins")
async def update_admin_settings(
    admin_ids: str = Form(...),
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    await set_setting_value(
        db, "admin_ids", admin_ids.strip(), "Admin Telegram IDs list"
    )
    settings.ADMIN_IDS = admin_ids.strip()
    return RedirectResponse("/admin/settings", status_code=status.HTTP_302_FOUND)


@router.post("/settings/loyalty")
async def update_loyalty_settings(
    loyalty_enabled: Optional[str] = Form(None),
    spend_per_point_irr: int = Form(100000),
    point_value_irr: int = Form(1000),
    referral_bonus_points: int = Form(5),
    min_redeem_points: int = Form(1),
    visitor_spend_per_point_irr: int = Form(100000),
    visitor_points_per_unit: int = Form(1),
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    enabled = loyalty_enabled in ["on", "true", "1", "yes"]
    await set_loyalty_config(
        db=db,
        enabled=enabled,
        spend_per_point_irr=max(1000, spend_per_point_irr),
        point_value_irr=max(100, point_value_irr),
        referral_bonus_points=max(0, referral_bonus_points),
        min_redeem_points=max(1, min_redeem_points),
        visitor_spend_per_point_irr=max(1000, visitor_spend_per_point_irr),
        visitor_points_per_unit=max(1, visitor_points_per_unit),
    )
    return RedirectResponse(
        "/admin/settings?success=loyalty_saved", status_code=status.HTTP_302_FOUND
    )


@router.post("/api/update-rates")
async def api_trigger_update_rates(
    admin: AdminUser = Depends(require_developer), db: AsyncSession = Depends(get_db)
):
    conf = await get_extended_pricing_config(db)
    base_curr = conf["base_currency"]
    custom_url = conf.get("custom_api_url") or None

    rate = await fetch_live_rate_by_currency(
        currency_code=base_curr, custom_url=custom_url
    )
    if not rate:
        rate = conf["effective_rate"]

    count = await update_all_product_prices(
        db,
        new_rate=rate,
        target_currency=base_curr,
        force=True,  # Always force reprice on manual button click
    )
    return JSONResponse(
        {"success": True, "currency": base_curr, "rate": rate, "updated_count": count}
    )


@router.post("/api/create-topics")
async def api_trigger_create_topics(
    request: Request,
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    force = request.query_params.get("force") in ("1", "true", "True")
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
            if isinstance(body, dict) and body.get("force"):
                force = True
        except Exception:
            pass

    conf = await ensure_supergroup_topics(bot, db, force_recreate=force)
    if conf.get("_errors"):
        err_msg = " | ".join(conf["_errors"])
        return JSONResponse(
            {
                "success": False,
                "detail": f"خطا در تنظیم تاپیک‌ها: {err_msg}",
                "topics": conf,
            },
            status_code=400,
        )
    return JSONResponse(
        {
            "success": True,
            "message": "تاپیک‌های سوپرگروه با موفقیت بررسی و تنظیم شدند.",
            "topics": conf,
        }
    )


@router.post("/api/backup")
async def api_trigger_backup(
    request: Request,
    admin: AdminUser = Depends(require_developer),
):
    try:
        backup_type = request.query_params.get("type", "db")
        if request.headers.get("content-type", "").startswith("application/json"):
            try:
                body = await request.json()
                if isinstance(body, dict) and "type" in body:
                    backup_type = body["type"]
            except Exception:
                pass

        if backup_type not in ("db", "full"):
            backup_type = "db"

        from app.services.backup import send_daily_backup_to_telegram

        await send_daily_backup_to_telegram(bot, backup_type=backup_type)
        return JSONResponse(
            {
                "success": True,
                "type": backup_type,
                "message": "فایل پشتیبان با موفقیت تهیه و به تاپیک تلگرام ارسال گردید.",
            }
        )
    except Exception as e:
        return JSONResponse({"success": False, "detail": str(e)}, status_code=500)


@router.get("/backup/download")
async def download_backup(
    type: str = Query("full", pattern="^(full|db)$"),
    admin: AdminUser = Depends(require_developer),
):
    """
    Downloads either:
    - 'full': Complete ZIP archive containing database and all uploads (branding, products, receipts)
    - 'db': Compressed SQLite database archive (.sqlite.gz)
    """
    from app.services.backup import create_full_system_backup, create_database_backup

    if type == "full":
        file_path = await create_full_system_backup()
        media_type = "application/zip"
    else:
        file_path = await create_database_backup()
        media_type = "application/gzip"

    if not file_path or not file_path.exists():
        raise HTTPException(status_code=500, detail="خطا در ایجاد فایل پشتیبان")

    return FileResponse(
        path=str(file_path), filename=file_path.name, media_type=media_type
    )


@router.post("/backup/restore")
async def restore_backup_endpoint(
    backup_file: UploadFile = File(...),
    restore_env: bool = Form(False),
    admin: AdminUser = Depends(require_developer),
):
    """
    Restores system from uploaded backup archive (.zip or .sqlite.gz or .sqlite):
    - Creates safety pre-restore backup
    - Restores database
    - Restores uploads if ZIP
    - Restores .env if requested and present in ZIP
    """
    if not backup_file.filename:
        raise HTTPException(
            status_code=400, detail="فایل بکاپ جهت بازیابی انتخاب نشده است."
        )

    valid_exts = (".zip", ".gz", ".sqlite", ".db")
    if not any(backup_file.filename.lower().endswith(ext) for ext in valid_exts):
        raise HTTPException(
            status_code=400,
            detail="فرمت فایل نامعتبر است. تنها فایل‌های با پسوند .zip، .sqlite.gz یا .sqlite مجاز هستند.",
        )

    backup_dir = settings.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    base_name = os.path.basename(backup_file.filename)
    safe_name = re.sub(r"[^\w\.-]", "_", base_name)
    temp_upload_path = (
        backup_dir
        / f"upload_restore_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_name}"
    )
    try:
        if not temp_upload_path.resolve().is_relative_to(backup_dir.resolve()):
            raise HTTPException(status_code=400, detail="مسیر فایل ارسالی نامعتبر است.")
    except AttributeError:
        # Fallback for older python Pathlib
        if not str(temp_upload_path.resolve()).startswith(str(backup_dir.resolve())):
            raise HTTPException(status_code=400, detail="مسیر فایل ارسالی نامعتبر است.")

    try:
        content = await backup_file.read()
        if len(content) < 100:
            raise HTTPException(status_code=400, detail="فایل ارسالی خالی یا ناقص است.")

        with open(temp_upload_path, "wb") as f:
            f.write(content)

        from app.services.backup import restore_system_backup

        result = await restore_system_backup(temp_upload_path, restore_env=restore_env)
        return JSONResponse(
            {
                "success": True,
                "message": "نسخه پشتیبان با موفقیت بازیابی شد.",
                "details": result,
            }
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Backup restore failed: {e}")
        raise HTTPException(
            status_code=500, detail=f"خطا در بازیابی نسخه پشتیبان: {str(e)}"
        )
    finally:
        try:
            if temp_upload_path.exists():
                temp_upload_path.unlink()
        except Exception:
            pass


@router.post("/settings/storefront")
async def settings_save_storefront(
    store_name: str = Form(...),
    store_description: str = Form(""),
    store_phone: str = Form(""),
    store_address: str = Form(""),
    storefront_domain: str = Form(""),
    storefront_url: str = Form(""),
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    """Save storefront identity, SEO description, and custom domain settings"""
    await set_setting_value(
        db, "store_name", store_name.strip(), "نام فروشگاه اینترنتی"
    )
    await set_setting_value(
        db, "store_description", store_description.strip(), "توضیحات متای فروشگاه"
    )
    await set_setting_value(db, "store_phone", store_phone.strip(), "تلفن تماس فروشگاه")
    await set_setting_value(db, "store_address", store_address.strip(), "آدرس فروشگاه")
    await set_setting_value(
        db,
        "storefront_domain",
        storefront_domain.strip(),
        "دامنه یا ساب‌دامنه اختصاصی سایت",
    )
    await set_setting_value(
        db, "storefront_url", storefront_url.strip(), "آدرس اینترنتی کامل سایت"
    )

    # Update runtime settings
    settings.STORE_NAME = store_name.strip()
    settings.STORE_DESCRIPTION = store_description.strip()
    settings.STORE_PHONE = store_phone.strip()
    settings.STORE_ADDRESS = store_address.strip()
    settings.STOREFRONT_DOMAIN = storefront_domain.strip()
    settings.STOREFRONT_URL = storefront_url.strip()

    return RedirectResponse(
        url="/admin/storefront?msg=تنظیمات+وب‌سایت+با+موفقیت+ذخیره+شد",
        status_code=status.HTTP_303_SEE_OTHER,
    )
