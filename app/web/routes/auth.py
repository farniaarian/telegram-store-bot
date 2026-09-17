from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, Request, Form, Response, status, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models.admin_user import AdminUser, AdminRole
from app.web.auth import (
    create_access_token,
    COOKIE_NAME,
    get_current_admin,
    verify_password,
    hash_password,
)
from app.utils.security import get_client_ip
import time
import asyncio

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

# In-memory store for brute-force mitigation: {ip_address: (attempts, lockout_until)}
_failed_logins = {}


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, db: AsyncSession = Depends(get_db)):
    if await get_current_admin(request, db):
        return RedirectResponse("/admin/dashboard", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse(
        request=request, name="login.html", context={"error": None}
    )


@router.post("/login", response_class=HTMLResponse)
async def process_login(
    request: Request,
    response: Response,
    username: str = Form(...),
    password: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    client_ip = get_client_ip(request)
    now = time.time()

    # Check rate limit (Max 5 attempts, lockout for 15 minutes)
    if client_ip in _failed_logins:
        attempts, lockout_until = _failed_logins[client_ip]
        if lockout_until and now < lockout_until:
            return templates.TemplateResponse(
                request=request,
                name="login.html",
                context={
                    "error": "دسترسی شما به دلیل تلاش‌های ناموفق مکرر مسدود شده است. لطفاً ۱۵ دقیقه دیگر تلاش کنید."
                },
                status_code=429,
            )
        if lockout_until and now > lockout_until:
            del _failed_logins[client_ip]

    clean_user = username.strip()

    # 1. Check DB for matching AdminUser
    res = await db.execute(select(AdminUser).where(AdminUser.username == clean_user))
    admin = res.scalar_one_or_none()

    authenticated = False
    if admin:
        if not admin.is_active:
            return templates.TemplateResponse(
                request=request,
                name="login.html",
                context={"error": "حساب کاربری شما مسدود یا غیرفعال شده است."},
                status_code=400,
            )
        if verify_password(password, admin.password_hash):
            authenticated = True
            admin.last_login_at = datetime.now(timezone.utc).replace(tzinfo=None)
            await db.commit()
    elif (
        clean_user == settings.WEB_ADMIN_USERNAME
        and password == settings.WEB_ADMIN_PASSWORD
    ):
        # Auto-seed Developer account from .env
        admin = AdminUser(
            username=settings.WEB_ADMIN_USERNAME,
            password_hash=hash_password(settings.WEB_ADMIN_PASSWORD),
            full_name="مدیر ارشد و توسعه‌دهنده (Developer)",
            role=AdminRole.DEVELOPER,
            permissions_json="[]",
            is_active=True,
            last_login_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
        db.add(admin)
        await db.commit()
        authenticated = True

    if authenticated and admin:
        if client_ip in _failed_logins:
            del _failed_logins[client_ip]

        token = create_access_token(
            {"sub": admin.username, "admin_id": admin.id, "role": admin.role}
        )
        target_path = "/admin/dashboard"
        if not admin.has_permission("dashboard"):
            if admin.has_permission("orders"):
                target_path = "/admin/orders"
            elif admin.has_permission("products") or admin.has_permission(
                "products_view"
            ):
                target_path = "/admin/products"
            elif admin.has_permission("users"):
                target_path = "/admin/users"
            elif admin.has_permission("cards"):
                target_path = "/admin/cards"
            elif admin.is_developer:
                target_path = "/admin/dashboard"

        is_secure = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto") == "https"
        )
        resp = RedirectResponse(target_path, status_code=status.HTTP_302_FOUND)
        resp.set_cookie(
            key=COOKIE_NAME,
            value=token,
            httponly=True,
            secure=is_secure,
            max_age=1 * 24 * 3600,  # 1 day, matches ACCESS_TOKEN_EXPIRE_DAYS
            samesite="lax",
        )
        return resp

    # Failed login handling
    attempts, _ = _failed_logins.get(client_ip, (0, None))
    attempts += 1
    if attempts >= 5:
        _failed_logins[client_ip] = (attempts, now + 900)  # 15 minutes lockout
    else:
        _failed_logins[client_ip] = (attempts, None)

    # Small delay to deter timing attacks and rapid brute-force
    await asyncio.sleep(1)

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": "نام کاربری یا رمز عبور اشتباه است!"},
        status_code=400,
    )


@router.get("/logout")
async def process_logout():
    resp = RedirectResponse("/admin/login", status_code=status.HTTP_302_FOUND)
    resp.delete_cookie(COOKIE_NAME)
    return resp
