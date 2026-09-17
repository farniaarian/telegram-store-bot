import json
from pathlib import Path
from typing import Optional, List
from fastapi import APIRouter, Request, Depends, Form, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.admin_user import AdminUser, AdminRole
from app.web.auth import require_developer, hash_password
from app.config import settings

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


@router.get("/admins", response_class=HTMLResponse)
async def list_admins_view(
    request: Request,
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    """Admin users and permission management page (Developer only)."""
    res = await db.execute(select(AdminUser).order_by(AdminUser.id.asc()))
    admins = res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="admins.html",
        context={
            "active_page": "admins",
            "current_admin": admin,
            "admins": admins,
            "roles": AdminRole.TITLES,
            "role_perms": {k: list(v) for k, v in AdminRole.ROLE_PERMISSIONS.items()},
        },
    )


@router.post("/admins/add")
async def add_admin_account(
    username: str = Form(...),
    password: str = Form(...),
    full_name: str = Form(...),
    role: str = Form(AdminRole.STORE_MANAGER),
    permissions: Optional[List[str]] = Form(None),
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    clean_user = username.strip().lower()
    clean_pass = password.strip()

    if not clean_user or not clean_pass:
        return RedirectResponse(
            "/admin/admins?error=empty_fields", status_code=status.HTTP_302_FOUND
        )

    # Check unique
    existing_res = await db.execute(
        select(AdminUser).where(AdminUser.username == clean_user)
    )
    if existing_res.scalar_one_or_none():
        return RedirectResponse(
            "/admin/admins?error=username_exists", status_code=status.HTTP_302_FOUND
        )

    perms_list = permissions or []
    new_admin = AdminUser(
        username=clean_user,
        password_hash=hash_password(clean_pass),
        full_name=full_name.strip(),
        role=role,
        permissions_json=json.dumps(perms_list),
        is_active=True,
    )
    db.add(new_admin)
    await db.commit()

    return RedirectResponse(
        "/admin/admins?success=created", status_code=status.HTTP_302_FOUND
    )


@router.post("/admins/{admin_id}/edit")
async def edit_admin_account(
    admin_id: int,
    full_name: str = Form(...),
    role: str = Form(...),
    new_password: Optional[str] = Form(None),
    permissions: Optional[List[str]] = Form(None),
    is_active: Optional[bool] = Form(True),
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    target = await db.get(AdminUser, admin_id)
    if not target:
        return RedirectResponse(
            "/admin/admins?error=not_found", status_code=status.HTTP_302_FOUND
        )

    # Protect against developer demoting themselves or deactivating themselves
    if target.id == admin.id:
        role = AdminRole.DEVELOPER
        is_active = True

    target.full_name = full_name.strip()
    target.role = role
    target.permissions_json = json.dumps(permissions or [])
    target.is_active = bool(is_active)

    if new_password and new_password.strip():
        target.password_hash = hash_password(new_password.strip())

    await db.commit()
    return RedirectResponse(
        "/admin/admins?success=updated", status_code=status.HTTP_302_FOUND
    )


@router.post("/admins/{admin_id}/toggle")
async def toggle_admin_account(
    admin_id: int,
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    if admin_id == admin.id:
        return RedirectResponse(
            "/admin/admins?error=cannot_toggle_self", status_code=status.HTTP_302_FOUND
        )

    target = await db.get(AdminUser, admin_id)
    if target and target.username != settings.WEB_ADMIN_USERNAME:
        target.is_active = not target.is_active
        await db.commit()

    return RedirectResponse(
        "/admin/admins?success=toggled", status_code=status.HTTP_302_FOUND
    )


@router.post("/admins/{admin_id}/delete")
async def delete_admin_account(
    admin_id: int,
    admin: AdminUser = Depends(require_developer),
    db: AsyncSession = Depends(get_db),
):
    if admin_id == admin.id:
        return RedirectResponse(
            "/admin/admins?error=cannot_delete_self", status_code=status.HTTP_302_FOUND
        )

    target = await db.get(AdminUser, admin_id)
    if target and target.username != settings.WEB_ADMIN_USERNAME:
        await db.delete(target)
        await db.commit()

    return RedirectResponse(
        "/admin/admins?success=deleted", status_code=status.HTTP_302_FOUND
    )
