import time
import hmac
import hashlib
import base64
import logging
from typing import Optional
from pathlib import Path

try:
    import jwt
    from jwt import PyJWKClient

    HAS_PYJWT = True
except ImportError:
    HAS_PYJWT = False
    from jose import jwt, jwk

from fastapi import APIRouter, Request, Depends, HTTPException, Query, Body, status
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from datetime import datetime, timezone
from app.config import settings
from app.database import get_db
from app.models.user import User, CustomerType
from app.models.order import Order, OrderItem
from app.models.wallet import WalletTransaction
from app.models.ticket import (
    Ticket,
    TicketMessage,
    TicketStatus,
    TicketPriority,
    TicketSenderType,
)
from app.services.gamification import (
    get_loyalty_config,
    convert_loyalty_points_to_wallet,
)

logger = logging.getLogger("store_bot.customer_auth")
router = APIRouter(tags=["Storefront Customer Authentication"])

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

CUSTOMER_COOKIE_NAME = "store_customer_session"
SESSION_MAX_AGE = 30 * 24 * 3600  # 30 days in seconds


def is_safe_redirect_url(url: Optional[str]) -> bool:
    """Ensure redirect URL is strictly a relative internal path, blocking protocol-relative and external schemes."""
    if not url:
        return False
    clean = url.strip()
    if (
        not clean.startswith("/")
        or clean.startswith("//")
        or "\\" in clean
        or "://" in clean
    ):
        return False
    return True


def generate_customer_session_token(user_id: int) -> str:
    """Generate tamper-proof signed customer session token"""
    ts = int(time.time())
    payload = f"{user_id}:{ts}"
    sig = hmac.new(
        settings.SECRET_KEY.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    raw = f"{payload}:{sig}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def verify_customer_session_token(token: str) -> Optional[int]:
    """Verify signed customer session token and return user_id if valid"""
    if not token:
        return None
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
        parts = raw.split(":")
        if len(parts) != 3:
            return None
        user_id_str, ts_str, sig = parts
        user_id = int(user_id_str)
        ts = int(ts_str)

        # Expiry check (30 days)
        if time.time() - ts > SESSION_MAX_AGE:
            return None

        expected_sig = hmac.new(
            settings.SECRET_KEY.encode(), f"{user_id}:{ts}".encode(), hashlib.sha256
        ).hexdigest()

        if hmac.compare_digest(expected_sig, sig):
            return user_id
        return None
    except Exception as e:
        logger.warning(f"Error parsing customer session token: {e}")
        return None


def generate_customer_magic_login_token(telegram_id: int) -> str:
    """Generate tamper-proof 10-minute magic login token for Telegram bot direct login"""
    ts = int(time.time())
    payload = f"magic:{telegram_id}:{ts}"
    sig = hmac.new(
        settings.SECRET_KEY.encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    raw = f"{payload}:{sig}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def verify_customer_magic_login_token(token: str) -> Optional[int]:
    """Verify magic login token and return telegram_id if valid and not expired"""
    if not token:
        return None
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
        parts = raw.split(":")
        if len(parts) != 4 or parts[0] != "magic":
            return None
        _, tg_id_str, ts_str, sig = parts
        tg_id = int(tg_id_str)
        ts = int(ts_str)
        if time.time() - ts > 600:  # 10 minutes
            return None
        expected_sig = hmac.new(
            settings.SECRET_KEY.encode(), f"magic:{tg_id}:{ts}".encode(), hashlib.sha256
        ).hexdigest()
        if hmac.compare_digest(expected_sig, sig):
            return tg_id
    except Exception:
        return None
    return None


async def get_current_customer(
    request: Request, db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    """Dependency to get currently authenticated storefront customer"""
    token = request.cookies.get(CUSTOMER_COOKIE_NAME)
    if not token:
        return None

    user_id = verify_customer_session_token(token)
    if not user_id:
        return None

    user = await db.get(User, user_id)
    if user and not user.is_blocked:
        return user
    return None


get_current_customer_optional = get_current_customer


def verify_telegram_authorization(auth_data: dict, bot_token: str) -> bool:
    """
    Verifies Telegram Login Widget authorization data according to Telegram official specification:
    1. Extract 'hash'
    2. Sort data alphabetically by key
    3. Concatenate key=value with newline
    4. Compute SHA256 of bot_token as secret key
    5. Compare HMAC-SHA256 of data_check_string using secret key
    6. Verify timestamp freshness (< 24 hours)
    """
    check_dict = auth_data.copy()
    received_hash = check_dict.pop("hash", None)
    if not received_hash or not bot_token:
        return False

    auth_date = check_dict.get("auth_date")
    if not auth_date:
        return False

    try:
        # Check freshness (max 24 hours)
        if time.time() - int(auth_date) > 86400:
            logger.warning("Telegram auth date is older than 24 hours.")
            return False
    except (ValueError, TypeError):
        return False

    data_check_string = "\n".join(
        f"{k}={check_dict[k]}"
        for k in sorted(check_dict.keys())
        if check_dict[k] is not None
    )

    secret_key = hashlib.sha256(bot_token.encode()).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(calculated_hash, received_hash)


_telegram_jwks_client = None
_telegram_jwks_cache: Optional[dict] = None
_telegram_jwks_cache_time: float = 0.0


def get_telegram_jwks_client():
    global _telegram_jwks_client
    if _telegram_jwks_client is None and HAS_PYJWT:
        _telegram_jwks_client = PyJWKClient(
            "https://oauth.telegram.org/.well-known/jwks.json",
            cache_keys=True,
            max_cached_keys=16,
        )
    return _telegram_jwks_client


def get_telegram_jwks_raw() -> dict:
    global _telegram_jwks_cache, _telegram_jwks_cache_time
    now = time.time()
    if _telegram_jwks_cache is None or (now - _telegram_jwks_cache_time > 3600):
        try:
            import httpx

            r = httpx.get(
                "https://oauth.telegram.org/.well-known/jwks.json", timeout=10.0
            )
            if r.status_code == 200:
                _telegram_jwks_cache = r.json()
                _telegram_jwks_cache_time = now
        except Exception as e:
            if _telegram_jwks_cache is None:
                raise e
    return _telegram_jwks_cache or {"keys": []}


def verify_telegram_id_token(id_token: str, bot_id: Optional[str] = None) -> dict:
    """
    Verifies Telegram OpenID Connect ID Token (RS256 JWT) using Telegram's official JWKS keys.
    Supports both PyJWT and python-jose.
    """
    if not id_token:
        raise ValueError("id_token is missing")

    expected_aud = bot_id or settings.telegram_bot_id

    if HAS_PYJWT:
        jwks = get_telegram_jwks_client()
        signing_key = jwks.get_signing_key_from_jwt(id_token)
        if not expected_aud:
            payload = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=["RS256"],
                issuer="https://oauth.telegram.org",
                options={"verify_aud": False},
            )
        else:
            payload = jwt.decode(
                id_token,
                signing_key.key,
                algorithms=["RS256"],
                audience=str(expected_aud),
                issuer="https://oauth.telegram.org",
            )
        return payload
    else:
        # Fallback to python-jose (already installed in base container)
        header = jwt.get_unverified_header(id_token)
        kid = header.get("kid")
        jwks_data = get_telegram_jwks_raw()
        key_dict = next(
            (k for k in jwks_data.get("keys", []) if k.get("kid") == kid), None
        )
        if not key_dict and jwks_data.get("keys"):
            key_dict = jwks_data["keys"][0]
        if not key_dict:
            raise ValueError("Unable to find signing key in Telegram JWKS")

        constructed_key = jwk.construct(key_dict)
        options = {"verify_aud": bool(expected_aud), "verify_iss": True}
        kwargs = {
            "algorithms": ["RS256"],
            "issuer": "https://oauth.telegram.org",
            "options": options,
        }
        if expected_aud:
            kwargs["audience"] = str(expected_aud)

        payload = jwt.decode(id_token, constructed_key, **kwargs)
        return payload


# In-memory fallback for bot login tokens if Redis is unavailable
_memory_bot_login_tokens: dict[str, dict] = {}
BOT_LOGIN_EXPIRY = 300  # 5 minutes


async def set_bot_login_token(token: str, data: dict):
    from app.services.cache import cache_set

    try:
        await cache_set(f"bot_login:{token}", data, expire=BOT_LOGIN_EXPIRY)
    except Exception as e:
        logger.debug(f"Redis cache_set error for bot_login: {e}")
    _memory_bot_login_tokens[token] = {**data, "_exp": time.time() + BOT_LOGIN_EXPIRY}


async def get_bot_login_token(token: str) -> Optional[dict]:
    from app.services.cache import cache_get

    try:
        cached = await cache_get(f"bot_login:{token}")
        if cached:
            return cached
    except Exception as e:
        logger.debug(f"Redis cache_get error for bot_login: {e}")

    mem = _memory_bot_login_tokens.get(token)
    if mem:
        if mem.get("_exp", 0) > time.time():
            return mem
        else:
            _memory_bot_login_tokens.pop(token, None)
    return None


async def delete_bot_login_token(token: str):
    from app.services.cache import cache_delete

    try:
        await cache_delete(f"bot_login:{token}")
    except Exception as e:
        logger.debug(f"Redis cache_delete error for bot_login: {e}")
    _memory_bot_login_tokens.pop(token, None)


@router.post("/api/auth/telegram/request-bot-login")
async def request_bot_login(payload: dict = Body(default={})):
    """
    Generates a secure single-use login token and deep link to authenticate via the Telegram Bot.
    Works seamlessly without VPN or Telegram widget restrictions.
    """
    import secrets
    from app.bot.bot_instance import bot

    token = secrets.token_urlsafe(16)
    bot_username = getattr(settings, "TELEGRAM_BOT_USERNAME", "") or ""
    if not bot_username:
        try:
            if bot and bot.token and not bot.token.startswith("1234567890:"):
                me = await bot.get_me()
                bot_username = me.username or ""
        except Exception as e:
            logger.warning(f"Could not fetch bot username: {e}")

    await set_bot_login_token(token, {"status": "pending", "created_at": time.time()})
    deep_link = (
        f"https://t.me/{bot_username}?start=login_{token}" if bot_username else ""
    )

    return {
        "success": True,
        "token": token,
        "bot_username": bot_username,
        "deep_link": deep_link,
    }


@router.get("/api/auth/telegram/check-bot-login")
async def check_bot_login(
    token: str = Query(...),
    next: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """
    Polls the status of the bot login token.
    When confirmed by user in Telegram, establishes the session cookie and returns redirect_url.
    """
    data = await get_bot_login_token(token)
    if not data:
        return {
            "success": False,
            "status": "expired",
            "detail": "کد ورود منقضی شده است. لطفاً مجدداً تلاش فرمایید.",
        }

    status_val = data.get("status")
    if status_val == "confirmed":
        user_id = data.get("user_id")
        user = await db.get(User, user_id) if user_id else None
        if not user and data.get("telegram_id"):
            res = await db.execute(
                select(User).where(User.telegram_id == data["telegram_id"])
            )
            user = res.scalar_one_or_none()

        if not user:
            return {
                "success": False,
                "status": "error",
                "detail": "حساب کاربری یافت نشد.",
            }

        if user.is_blocked:
            return {
                "success": False,
                "status": "blocked",
                "detail": "حساب کاربری شما مسدود شده است.",
            }

        # Clear token once consumed
        await delete_bot_login_token(token)

        dest_url = next or "/my-account"
        if not is_safe_redirect_url(dest_url):
            dest_url = "/my-account"

        session_token = generate_customer_session_token(user.id)
        response = JSONResponse(
            {
                "success": True,
                "status": "confirmed",
                "redirect_url": dest_url,
                "user_name": user.full_name,
            }
        )
        response.set_cookie(
            key=CUSTOMER_COOKIE_NAME,
            value=session_token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=False,
        )
        return response

    elif status_val == "cancelled":
        await delete_bot_login_token(token)
        return {
            "success": False,
            "status": "cancelled",
            "detail": "درخواست ورود توسط شما در تلگرام لغو شد.",
        }

    return {"success": False, "status": "pending"}


@router.post("/api/auth/telegram/webapp-login")
async def telegram_webapp_login(
    payload: dict = Body(...), db: AsyncSession = Depends(get_db)
):
    """
    Silent instant login when opening within Telegram Mini App (validates initData signature).
    """
    init_data = payload.get("init_data")
    if not init_data:
        raise HTTPException(
            status_code=400, detail="اطلاعات init_data تلگرام ارسال نشده است."
        )

    from app.web.auth import validate_webapp_init_data

    validated = validate_webapp_init_data(init_data, settings.BOT_TOKEN)
    if not validated or "user" not in validated:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="اعتبارسنجی مینی‌اپ تلگرام ناموفق بود.",
        )

    tg_user = validated["user"]
    tg_id = int(tg_user.get("id"))
    username = tg_user.get("username")
    first_name = tg_user.get("first_name", "")
    last_name = tg_user.get("last_name", "")
    full_name = f"{first_name} {last_name}".strip() or username or f"User_{tg_id}"

    res = await db.execute(select(User).where(User.telegram_id == tg_id))
    user = res.scalar_one_or_none()
    if not user:
        user = User(
            telegram_id=tg_id,
            username=username,
            full_name=full_name,
            customer_type=CustomerType.RETAIL.value,
            preferred_currency="IRT",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    else:
        if username and user.username != username:
            user.username = username
        if full_name and not user.full_name:
            user.full_name = full_name
        await db.commit()

    if user.is_blocked:
        raise HTTPException(status_code=403, detail="حساب کاربری شما مسدود شده است.")

    dest_url = payload.get("next") or "/my-account"
    if not is_safe_redirect_url(dest_url):
        dest_url = "/my-account"

    session_token = generate_customer_session_token(user.id)
    response = JSONResponse(
        {
            "success": True,
            "redirect_url": dest_url,
            "user_name": user.full_name,
        }
    )
    response.set_cookie(
        key=CUSTOMER_COOKIE_NAME,
        value=session_token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=False,
    )
    return response


@router.get("/auth/magic-login")
async def magic_login_endpoint(
    token: str = Query(...),
    next: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Instant login endpoint for Telegram Bot magic links"""
    tg_id = verify_customer_magic_login_token(token)
    if not tg_id:
        return RedirectResponse("/auth/login?error=invalid_magic_token", status_code=303)

    res = await db.execute(select(User).where(User.telegram_id == tg_id))
    user = res.scalar_one_or_none()
    if not user or user.is_blocked:
        return RedirectResponse("/auth/login?error=user_not_found", status_code=303)

    dest_url = next or "/my-account"
    if not is_safe_redirect_url(dest_url):
        dest_url = "/my-account"

    session_token = generate_customer_session_token(user.id)
    response = RedirectResponse(dest_url, status_code=303)
    response.set_cookie(
        key=CUSTOMER_COOKIE_NAME,
        value=session_token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=False,
    )
    return response


@router.get("/auth/login", response_class=HTMLResponse)
async def customer_login_page(
    request: Request,
    next: Optional[str] = Query(None),
    customer: Optional[User] = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
):
    """Renders the official Telegram Login Widget page for storefront customers"""
    if customer:
        return RedirectResponse(url=next or "/my-account", status_code=302)

    from app.web.routes.storefront import get_common_context

    ctx = await get_common_context(request, db)
    ctx["current_route"] = "login"
    ctx["next_url"] = next or "/my-account"

    return templates.TemplateResponse(
        request=request, name="store/login.html", context=ctx
    )


@router.get("/api/auth/telegram/callback")
async def telegram_login_callback(
    request: Request,
    id: int = Query(...),
    first_name: Optional[str] = Query(None),
    last_name: Optional[str] = Query(None),
    username: Optional[str] = Query(None),
    photo_url: Optional[str] = Query(None),
    auth_date: int = Query(...),
    hash: str = Query(...),
    next: Optional[str] = Query("/my-account"),
    db: AsyncSession = Depends(get_db),
):
    """
    Handles GET callback from Telegram Login Widget when user authorizes with Telegram.
    Verifies cryptographic hash and establishes customer session.
    """
    auth_data = {
        "id": id,
        "first_name": first_name,
        "last_name": last_name,
        "username": username,
        "photo_url": photo_url,
        "auth_date": auth_date,
        "hash": hash,
    }

    bot_token = settings.BOT_TOKEN
    if not verify_telegram_authorization(auth_data, bot_token):
        logger.warning(f"Invalid Telegram auth attempt for tg_id={id}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="اعتبارسنجی ورود با تلگرام ناموفق بود. لطفاً مجدداً امتحان فرمایید.",
        )

    # Find or create User
    res = await db.execute(select(User).where(User.telegram_id == id))
    user = res.scalar_one_or_none()

    full_name = (
        f"{first_name or ''} {last_name or ''}".strip() or username or f"User_{id}"
    )

    if not user:
        user = User(
            telegram_id=id,
            username=username,
            full_name=full_name,
            customer_type=CustomerType.RETAIL.value,
            preferred_currency="IRT",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        logger.info(f"Created new user #{user.id} via Telegram Login (tg_id={id})")
    else:
        # Update details if changed
        if username and user.username != username:
            user.username = username
        if full_name and not user.full_name:
            user.full_name = full_name
        await db.commit()

    if user.is_blocked:
        raise HTTPException(status_code=403, detail="حساب کاربری شما مسدود شده است.")

    token = generate_customer_session_token(user.id)
    dest_url = next or "/my-account"
    if not is_safe_redirect_url(dest_url):
        dest_url = "/my-account"

    response = RedirectResponse(url=dest_url, status_code=302)
    response.set_cookie(
        key=CUSTOMER_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=False,  # allows localhost & HTTP/HTTPS
    )
    return response


@router.post("/api/auth/telegram/oidc-callback")
async def telegram_oidc_login_callback(
    payload: dict = Body(...), db: AsyncSession = Depends(get_db)
):
    """
    Handles POST callback from Telegram Login Library (OpenID Connect / telegram-login.js).
    Receives id_token, verifies signature with Telegram JWKS, and establishes customer session.
    """
    id_token = payload.get("id_token")
    if not id_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="توکن شناسایی تلگرام ارسال نشده است.",
        )

    try:
        claims = verify_telegram_id_token(id_token)
    except Exception as e:
        logger.warning(f"Failed to verify Telegram ID token: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="اعتبارسنجی ورود با تلگرام ناموفق بود. لطفاً مجدداً امتحان فرمایید.",
        )

    # Extract user information from verified claims
    tg_id_val = claims.get("id") or claims.get("sub")
    if not tg_id_val:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="شناسه کاربری تلگرام در توکن یافت نشد.",
        )

    try:
        tg_id = int(tg_id_val)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="شناسه تلگرام نامعتبر است."
        )

    username = claims.get("preferred_username")
    first_name = claims.get("given_name")
    last_name = claims.get("family_name")
    full_name_claim = claims.get("name")
    phone_number = claims.get("phone_number")

    full_name = (
        full_name_claim
        or f"{first_name or ''} {last_name or ''}".strip()
        or username
        or f"User_{tg_id}"
    )

    # Find or create User
    res = await db.execute(select(User).where(User.telegram_id == tg_id))
    user = res.scalar_one_or_none()

    if not user:
        user = User(
            telegram_id=tg_id,
            username=username,
            full_name=full_name,
            phone_number=str(phone_number) if phone_number else None,
            customer_type=CustomerType.RETAIL.value,
            preferred_currency="IRT",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        logger.info(f"Created new user #{user.id} via Telegram OIDC (tg_id={tg_id})")
    else:
        # Update user details if available
        if username and user.username != username:
            user.username = username
        if full_name and (not user.full_name or user.full_name.startswith("User_")):
            user.full_name = full_name
        if phone_number and not user.phone_number:
            user.phone_number = str(phone_number)
        await db.commit()

    if user.is_blocked:
        raise HTTPException(status_code=403, detail="حساب کاربری شما مسدود شده است.")

    token = generate_customer_session_token(user.id)
    dest_url = payload.get("next") or "/my-account"
    if not is_safe_redirect_url(dest_url):
        dest_url = "/my-account"

    response = JSONResponse(
        {
            "success": True,
            "message": f"خوش آمدید، {user.full_name}!",
            "redirect_url": dest_url,
        }
    )
    response.set_cookie(
        key=CUSTOMER_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=False,
    )
    return response


@router.post("/api/auth/telegram/ajax-login")
async def telegram_ajax_login(
    payload: dict = Body(...), db: AsyncSession = Depends(get_db)
):
    """
    Handles POST callback from Telegram Login Widget (data-onauth callback).
    """
    if payload.get("id_token"):
        return await telegram_oidc_login_callback(payload, db)
    bot_token = settings.BOT_TOKEN
    if not verify_telegram_authorization(payload, bot_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="اطلاعات احراز هویت تلگرام معتبر نیست.",
        )

    tg_id = int(payload.get("id"))
    first_name = payload.get("first_name")
    last_name = payload.get("last_name")
    username = payload.get("username")

    res = await db.execute(select(User).where(User.telegram_id == tg_id))
    user = res.scalar_one_or_none()
    full_name = (
        f"{first_name or ''} {last_name or ''}".strip() or username or f"User_{tg_id}"
    )

    if not user:
        user = User(
            telegram_id=tg_id,
            username=username,
            full_name=full_name,
            customer_type=CustomerType.RETAIL.value,
            preferred_currency="IRT",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    else:
        if username:
            user.username = username
        if full_name and not user.full_name:
            user.full_name = full_name
        await db.commit()

    if user.is_blocked:
        raise HTTPException(status_code=403, detail="حساب کاربری شما مسدود شده است.")

    token = generate_customer_session_token(user.id)
    dest_url = payload.get("next") or "/my-account"
    if not is_safe_redirect_url(dest_url):
        dest_url = "/my-account"
    response = JSONResponse(
        {
            "success": True,
            "message": f"خوش آمدید، {user.full_name}!",
            "redirect_url": dest_url,
        }
    )
    response.set_cookie(
        key=CUSTOMER_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=False,
    )
    return response


@router.get("/api/auth/logout")
async def customer_logout():
    """Logs out the customer by deleting the session cookie"""
    response = RedirectResponse(url="/", status_code=302)
    response.delete_cookie(key=CUSTOMER_COOKIE_NAME)
    return response


@router.get("/my-account", response_class=HTMLResponse)
async def customer_account_dashboard(
    request: Request,
    customer: Optional[User] = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
):
    """Customer Account Dashboard: Profile, Orders, Referrals, and Points Conversion"""
    if not customer:
        return RedirectResponse(url="/auth/login?next=/my-account", status_code=302)

    from app.web.routes.storefront import get_common_context

    ctx = await get_common_context(request, db)
    ctx["current_route"] = "my_account"
    ctx["customer"] = customer
    ctx["is_visitor"] = customer.is_visitor
    ctx["is_wholesale"] = customer.is_wholesale

    # Fetch customer orders with items
    o_res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.items).selectinload(OrderItem.product),
            selectinload(Order.items).selectinload(OrderItem.variation),
        )
        .where(Order.user_id == customer.id)
        .order_by(Order.id.desc())
    )
    orders = o_res.scalars().all()
    ctx["orders"] = orders

    # Fetch customer's sub-users (referrals)
    ref_res = await db.execute(
        select(User)
        .options(selectinload(User.orders))
        .where(User.referrer_id == customer.id)
        .order_by(User.id.desc())
    )
    sub_users = ref_res.scalars().all()

    # Calculate statistics for each sub-user
    sub_users_data = []
    total_sub_orders_count = 0
    total_sub_orders_amount = 0

    for su in sub_users:
        su_orders = [
            o
            for o in (su.orders or [])
            if o.status in ["APPROVED", "SHIPPED", "COMPLETED"]
        ]
        su_spend = sum(o.total_amount_irr or 0 for o in su_orders)
        total_sub_orders_count += len(su_orders)
        total_sub_orders_amount += su_spend

        sub_users_data.append(
            {
                "user": su,
                "orders_count": len(su_orders),
                "total_spend_irr": su_spend,
                "orders": sorted(su_orders, key=lambda x: x.id, reverse=True),
            }
        )

    ctx["sub_users"] = sub_users_data
    ctx["sub_users_count"] = len(sub_users)
    ctx["total_sub_orders_count"] = total_sub_orders_count
    ctx["total_sub_orders_amount"] = total_sub_orders_amount

    # Loyalty settings for conversion
    loyalty_cfg = await get_loyalty_config(db)
    ctx["loyalty_config"] = loyalty_cfg
    ctx["point_value_irr"] = loyalty_cfg["point_value_irr"]
    ctx["min_redeem_points"] = loyalty_cfg["min_redeem_points"]
    ctx["points_cash_value"] = (customer.loyalty_points or 0) * loyalty_cfg[
        "point_value_irr"
    ]

    # Referral link
    bot_username = ctx.get("telegram_bot_username") or "StoreBot"
    ctx["referral_link"] = (
        f"https://t.me/{bot_username}?start=ref_{customer.telegram_id}"
    )

    # Recent wallet transactions
    tx_res = await db.execute(
        select(WalletTransaction)
        .where(WalletTransaction.user_id == customer.id)
        .order_by(WalletTransaction.id.desc())
        .limit(10)
    )
    ctx["wallet_transactions"] = tx_res.scalars().all()

    # Customer Support Tickets
    t_res = await db.execute(
        select(Ticket)
        .options(selectinload(Ticket.messages))
        .where(Ticket.user_id == customer.id)
        .order_by(Ticket.id.desc())
    )
    ctx["tickets"] = t_res.scalars().all()

    return templates.TemplateResponse(
        request=request, name="store/my_account.html", context=ctx
    )


@router.post("/api/customer/convert-points")
async def api_customer_convert_points(
    payload: dict = Body(...),
    customer: Optional[User] = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
):
    """Converts customer loyalty points to wallet balance"""
    if not customer:
        raise HTTPException(
            status_code=401, detail="لطفاً ابتدا وارد حساب کاربری خود شوید."
        )

    points_req = payload.get("points")
    points_to_convert = int(points_req) if points_req is not None else None

    success, msg, converted, credited_irr = await convert_loyalty_points_to_wallet(
        db=db, user_id=customer.id, points_to_convert=points_to_convert
    )

    if not success:
        raise HTTPException(status_code=400, detail=msg)

    await db.refresh(customer)
    return {
        "success": True,
        "message": msg,
        "converted_points": converted,
        "credited_amount_irr": credited_irr,
        "new_wallet_balance_irr": customer.wallet_balance_irr,
        "new_loyalty_points": customer.loyalty_points,
    }


@router.post("/api/customer/profile")
async def api_customer_update_profile(
    payload: dict = Body(...),
    customer: Optional[User] = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
):
    """Updates customer profile and shipping address from web dashboard"""
    if not customer:
        raise HTTPException(
            status_code=401, detail="لطفاً ابتدا وارد حساب کاربری خود شوید."
        )

    full_name = payload.get("full_name")
    phone_number = payload.get("phone_number")
    address = payload.get("address")
    postal_code = payload.get("postal_code")

    if full_name is not None:
        customer.full_name = str(full_name).strip()
    if phone_number is not None:
        customer.phone_number = str(phone_number).strip()
    if address is not None:
        customer.address = str(address).strip()
    if postal_code is not None:
        customer.postal_code = str(postal_code).strip()

    await db.commit()
    await db.refresh(customer)

    return {
        "success": True,
        "message": "اطلاعات حساب با موفقیت ذخیره شد.",
        "customer": {
            "id": customer.id,
            "full_name": customer.full_name,
            "phone_number": customer.phone_number,
            "address": customer.address,
            "postal_code": customer.postal_code,
        },
    }


@router.post("/api/customer/tickets")
async def api_customer_create_ticket(
    payload: dict = Body(...),
    customer: Optional[User] = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
):
    """Creates a new support ticket from web customer dashboard"""
    if not customer:
        raise HTTPException(
            status_code=401, detail="لطفاً ابتدا وارد حساب کاربری خود شوید."
        )

    subject = str(payload.get("subject", "")).strip()
    message = str(payload.get("message", "")).strip()
    priority = str(payload.get("priority", "MEDIUM")).strip().upper()

    if not subject:
        raise HTTPException(status_code=400, detail="موضوع تیکت الزامی است.")
    if not message:
        raise HTTPException(status_code=400, detail="متن پیام تیکت الزامی است.")

    if priority not in [p.value for p in TicketPriority]:
        priority = TicketPriority.MEDIUM.value

    new_ticket = Ticket(
        user_id=customer.id,
        subject=subject,
        status=TicketStatus.OPEN.value,
        priority=priority,
    )
    db.add(new_ticket)
    await db.commit()
    await db.refresh(new_ticket)

    first_msg = TicketMessage(
        ticket_id=new_ticket.id,
        sender_type=TicketSenderType.USER.value,
        message=message,
    )
    db.add(first_msg)
    await db.commit()

    return {
        "success": True,
        "message": "تیکت با موفقیت ایجاد شد.",
        "ticket_id": new_ticket.id,
    }


@router.get("/api/customer/tickets/{ticket_id}")
async def api_customer_get_ticket(
    ticket_id: int,
    customer: Optional[User] = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
):
    """Fetches ticket details and messages for customer"""
    if not customer:
        raise HTTPException(
            status_code=401, detail="لطفاً ابتدا وارد حساب کاربری خود شوید."
        )

    res = await db.execute(
        select(Ticket)
        .options(selectinload(Ticket.messages))
        .where(Ticket.id == ticket_id, Ticket.user_id == customer.id)
    )
    ticket = res.scalar_one_or_none()
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد.")

    messages = sorted(ticket.messages, key=lambda m: m.created_at)

    return {
        "success": True,
        "ticket": {
            "id": ticket.id,
            "subject": ticket.subject,
            "status": ticket.status,
            "priority": ticket.priority,
            "created_at": ticket.created_at.strftime("%Y/%m/%d %H:%M")
            if ticket.created_at
            else "",
            "messages": [
                {
                    "id": m.id,
                    "sender_type": m.sender_type,
                    "sender_name": m.sender_admin_name
                    if m.sender_type == "ADMIN"
                    else (customer.full_name or "شما"),
                    "message": m.message,
                    "created_at": m.created_at.strftime("%Y/%m/%d %H:%M")
                    if m.created_at
                    else "",
                }
                for m in messages
            ],
        },
    }


@router.post("/api/customer/tickets/{ticket_id}/reply")
async def api_customer_reply_ticket(
    ticket_id: int,
    payload: dict = Body(...),
    customer: Optional[User] = Depends(get_current_customer),
    db: AsyncSession = Depends(get_db),
):
    """Submits a customer reply to an existing open ticket"""
    if not customer:
        raise HTTPException(
            status_code=401, detail="لطفاً ابتدا وارد حساب کاربری خود شوید."
        )

    message = str(payload.get("message", "")).strip()
    if not message:
        raise HTTPException(status_code=400, detail="متن پاسخ الزامی است.")

    res = await db.execute(
        select(Ticket).where(Ticket.id == ticket_id, Ticket.user_id == customer.id)
    )
    ticket = res.scalar_one_or_none()
    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت یافت نشد.")

    if ticket.status == TicketStatus.CLOSED.value:
        raise HTTPException(
            status_code=400,
            detail="این تیکت بسته شده است و امکان ارسال پاسخ وجود ندارد.",
        )

    new_msg = TicketMessage(
        ticket_id=ticket.id,
        sender_type=TicketSenderType.USER.value,
        message=message,
    )
    db.add(new_msg)
    ticket.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()

    return {"success": True, "message": "پاسخ شما با موفقیت ثبت شد."}
