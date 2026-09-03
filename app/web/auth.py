from datetime import datetime, timedelta
from typing import Optional
from fastapi import Request, HTTPException, status, Depends
from fastapi.responses import RedirectResponse
from jose import jwt, JWTError

from app.config import settings

ALGORITHM = "HS256"
COOKIE_NAME = "store_admin_session"
ACCESS_TOKEN_EXPIRE_DAYS = 7

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=ALGORITHM)

def verify_token(token: str) -> Optional[str]:
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        return username
    except JWTError:
        return None

async def get_current_admin(request: Request) -> Optional[str]:
    """Retrieves authenticated admin from cookie, or None"""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    username = verify_token(token)
    if username != settings.WEB_ADMIN_USERNAME:
        return None
    return username

async def require_admin(request: Request) -> str:
    """Dependency that redirects to /admin/login if not logged in"""
    admin = await get_current_admin(request)
    if not admin:
        raise HTTPException(
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Location": "/admin/login"}
        )
    return admin
