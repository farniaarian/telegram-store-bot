from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Request, Depends, Form, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.services.storefront_settings import (
    get_storefront_settings,
    update_storefront_settings,
    DEFAULT_STOREFRONT_CONFIG
)
from app.utils.security import sanitize_text

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


@router.get("/storefront", response_class=HTMLResponse)
async def storefront_manager_view(
    request: Request,
    admin: AdminUser = Depends(require_permission("storefront")),
    db: AsyncSession = Depends(get_db)
):
    """Admin Storefront Customization & CMS Manager"""
    sf_cfg = await get_storefront_settings(db)
    msg = request.query_params.get("msg")
    error = request.query_params.get("error")

    return templates.TemplateResponse(
        request=request,
        name="storefront_manager.html",
        context={
            "active_page": "storefront",
            "current_admin": admin,
            "sf": sf_cfg,
            "msg": msg,
            "error": error
        }
    )


@router.post("/storefront", response_class=HTMLResponse)
async def update_storefront_manager(
    request: Request,
    admin: AdminUser = Depends(require_permission("storefront")),
    db: AsyncSession = Depends(get_db)
):
    """Save updated storefront CMS settings"""
    form_data = await request.form()
    data_to_update = {}

    HTML_SNIPPET_KEYS = {"enamad_code", "samandehi_code", "custom_trust_html"}

    for key in DEFAULT_STOREFRONT_CONFIG.keys():
        if key in form_data:
            val = form_data.get(key)
            if val is not None:
                if key in HTML_SNIPPET_KEYS:
                    # Allow raw HTML snippet for Enamad, Samandehi, or trust badges (up to 4000 chars)
                    data_to_update[key] = str(val).strip()[:4000]
                else:
                    # Sanitize text inputs
                    clean_val = sanitize_text(str(val), max_length=2000)
                    data_to_update[key] = clean_val
        elif key in ("announcement_enabled", "trust_badges_enabled"):
            # Checkbox unselected
            data_to_update[key] = "false"

    if "announcement_enabled" in form_data:
        data_to_update["announcement_enabled"] = "true"

    if "trust_badges_enabled" in form_data:
        data_to_update["trust_badges_enabled"] = "true"

    try:
        await update_storefront_settings(db, data_to_update)
        return RedirectResponse(
            url="/admin/storefront?saved=1&msg=تنظیمات+با+موفقیت+ذخیره+و+در+سایت+اعمال+شد",
            status_code=status.HTTP_303_SEE_OTHER
        )
    except Exception as e:
        return RedirectResponse(
            url=f"/admin/storefront?error=خطا+در+ذخیره+تنظیمات:+{e}",
            status_code=status.HTTP_303_SEE_OTHER
        )
