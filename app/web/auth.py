import os
import time
import hmac
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional, Callable
from fastapi import Request, HTTPException, status, Depends, Header
from jose import jwt, JWTError
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from urllib.parse import parse_qsl

from app.config import settings
from app.database import get_db, get_session_context
from app.models.admin_user import AdminUser, AdminRole

ALGORITHM = "HS256"
COOKIE_NAME = "store_admin_session"
ACCESS_TOKEN_EXPIRE_DAYS = (
    1  # Admin sessions expire daily for security; re-login required each day
)


def hash_password(password: str) -> str:
    """Hash password using PBKDF2-HMAC-SHA256 with 100,000 rounds and random salt."""
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100000)
    return f"{salt.hex()}${key.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify plain password against hashed password in constant time."""
    try:
        salt_hex, key_hex = hashed_password.split("$")
        salt = bytes.fromhex(salt_hex)
        expected_key = bytes.fromhex(key_hex)
        key = hashlib.pbkdf2_hmac(
            "sha256", plain_password.encode("utf-8"), salt, 100000
        )
        return hmac.compare_digest(key, expected_key)
    except Exception:
        return False


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc).replace(tzinfo=None) + (
        expires_delta or timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=ALGORITHM)


def verify_token(token: str) -> Optional[str]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        return username
    except JWTError:
        return None


async def get_current_admin(
    request: Request, db: Optional[AsyncSession] = None
) -> Optional[AdminUser]:
    """Retrieves authenticated AdminUser from cookie, or None."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    username = verify_token(token)
    if not username:
        return None

    async def _fetch(session: AsyncSession) -> Optional[AdminUser]:
        res = await session.execute(
            select(AdminUser).where(AdminUser.username == username)
        )
        admin = res.scalar_one_or_none()
        if not admin and username == settings.WEB_ADMIN_USERNAME:
            # Auto-seed Developer account if missing
            admin = AdminUser(
                username=settings.WEB_ADMIN_USERNAME,
                password_hash=hash_password(settings.WEB_ADMIN_PASSWORD),
                full_name="مدیر ارشد و توسعه‌دهنده (Developer)",
                role=AdminRole.DEVELOPER,
                permissions_json="[]",
                is_active=True,
            )
            session.add(admin)
            await session.commit()
        return admin

    if db:
        admin = await _fetch(db)
    else:
        async with get_session_context() as session:
            admin = await _fetch(session)

    if not admin or not admin.is_active:
        return None
    return admin


async def require_admin(
    request: Request, db: AsyncSession = Depends(get_db)
) -> AdminUser:
    """Dependency that redirects to /admin/login if not logged in."""
    admin = await get_current_admin(request, db)
    if not admin:
        raise HTTPException(
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Location": "/admin/login"},
        )
    return admin


# Backward-compatibility alias
check_admin_auth = require_admin


def require_permission(perm: str) -> Callable:
    """Dependency generator that verifies the admin has the specified permission."""

    async def _check_perm(admin: AdminUser = Depends(require_admin)) -> AdminUser:
        if not admin.has_permission(perm):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"شما دسترسی لازم ({perm}) برای مشاهده یا انجام عملیات در این بخش را ندارید.",
            )
        return admin

    return _check_perm


async def require_developer(admin: AdminUser = Depends(require_admin)) -> AdminUser:
    """Dependency that ensures only DEVELOPER role can access."""
    if not admin.is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="دسترسی به این بخش صرفاً مخصوص مدیر ارشد و توسعه‌دهنده (Developer) است.",
        )
    return admin


def validate_webapp_init_data(init_data: str, bot_token: str) -> Optional[dict]:
    """
    Validate Telegram Mini App initData signature using bot_token.
    Returns parsed dictionary of user data if valid, None otherwise.
    """
    try:
        if not init_data:
            return None

        parsed_data = dict(parse_qsl(init_data))
        if "hash" not in parsed_data:
            return None

        hash_val = parsed_data.pop("hash")
        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(parsed_data.items())
        )

        secret_key = hmac.new(
            b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
        ).digest()
        calculated_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        if hmac.compare_digest(calculated_hash, hash_val):
            # Verify auth_date freshness (maximum 24 hours, and reject future timestamps)
            auth_date_str = parsed_data.get("auth_date")
            if auth_date_str:
                try:
                    auth_ts = int(auth_date_str)
                    now_ts = time.time()
                    if (now_ts - auth_ts > 86400) or (auth_ts - now_ts > 300):
                        return None
                except (ValueError, TypeError):
                    return None

            import json

            if "user" in parsed_data:
                parsed_data["user"] = json.loads(parsed_data["user"])
            return parsed_data
        return None
    except Exception:
        return None


async def get_current_webapp_user(
    authorization: Optional[str] = Header(None),
) -> Optional[dict]:
    """
    Extracts and validates Telegram initData from the Authorization header (Format: 'tma <initData>').
    Returns a dictionary containing the validated initData, specifically 'user' object.
    Raises 401 if invalid or missing (unless guest logic is used elsewhere).
    """
    if not authorization or not authorization.startswith("tma "):
        return None

    init_data = authorization[4:].strip()
    validated_data = validate_webapp_init_data(init_data, settings.BOT_TOKEN)

    if not validated_data or "user" not in validated_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="احراز هویت مینی‌اپ نامعتبر است (Invalid Telegram WebApp Signature).",
        )

    return validated_data["user"]
