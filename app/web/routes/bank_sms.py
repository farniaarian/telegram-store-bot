import logging
import hmac
from typing import Optional
from fastapi import APIRouter, Request, Depends, HTTPException, Query, Header, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.bot.bot_instance import bot
from app.services.bank_sms_parser import BankSMSParser
from app.services.bank_sms_service import BankSMSService
from app.web.auth import require_permission
from app.models.admin_user import AdminUser

logger = logging.getLogger("store_bot.bank_sms_webhook")
router = APIRouter(tags=["Bank SMS Auto-Verification"])


class SMSWebhookPayload(BaseModel):
    message: Optional[str] = None
    text: Optional[str] = None
    content: Optional[str] = None
    body: Optional[str] = None
    sender: Optional[str] = None
    from_number: Optional[str] = None


class TestSMSSimulatorRequest(BaseModel):
    sms_text: str
    sender: Optional[str] = ""


def verify_sms_webhook_token(
    request: Request,
    x_sms_secret: Optional[str] = Header(None, alias="X-SMS-Secret"),
    secret_query: Optional[str] = Query(None, alias="secret"),
):
    """Ensure incoming webhook request has valid secret token configured in settings"""
    expected = (settings.BANK_SMS_WEBHOOK_SECRET or "").strip()
    insecure_defaults = ["sms-secret-token-change-in-production", "change-me", "secret"]
    if not expected or expected.lower() in insecure_defaults:
        # If secret not configured in .env or using insecure default, reject for safety
        logger.warning(
            "Bank SMS Webhook rejected: BANK_SMS_WEBHOOK_SECRET is empty or using insecure default"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bank SMS Webhook secret is not configured on the server.",
        )

    # Check X-SMS-Secret header or ?secret= query or Authorization: Bearer <secret>
    auth_header = request.headers.get("Authorization", "")
    bearer_token = ""
    if auth_header.lower().startswith("bearer "):
        bearer_token = auth_header[7:].strip()

    token_provided = x_sms_secret or secret_query or bearer_token or ""
    if not hmac.compare_digest(token_provided.strip(), expected):
        logger.warning(
            f"Unauthorized SMS webhook attempt from {request.client.host if request.client else 'unknown'}"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing SMS Webhook Secret.",
        )
    return True


@router.post("/api/payments/bank-sms-webhook")
async def bank_sms_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _authorized: bool = Depends(verify_sms_webhook_token),
):
    """
    Public webhook endpoint to receive forwarded bank deposit SMS notifications
    from Android SMS Forwarder, Tasker, or GSM Gateway.
    """
    if not getattr(settings, "BANK_SMS_AUTO_VERIFY_ENABLED", True):
        return {
            "success": False,
            "reason": "BANK_SMS_AUTO_VERIFY_ENABLED is set to False",
        }

    raw_text = ""
    sender = ""

    # Try parsing JSON payload
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            body_json = await request.json()
            if isinstance(body_json, dict):
                raw_text = (
                    body_json.get("message")
                    or body_json.get("text")
                    or body_json.get("content")
                    or body_json.get("body")
                    or body_json.get("sms")
                    or ""
                )
                sender = str(
                    body_json.get("sender")
                    or body_json.get("from")
                    or body_json.get("from_number")
                    or ""
                )
        except Exception:
            pass

    # Fallback to plain text / raw body if not found
    if not raw_text:
        body_bytes = await request.body()
        raw_text = body_bytes.decode("utf-8", errors="ignore").strip()

    if not raw_text:
        raise HTTPException(
            status_code=400, detail="Could not extract SMS text from request body."
        )

    result = await BankSMSService.process_incoming_sms(
        raw_text=raw_text, sender=sender, db=db, bot=bot
    )
    return result


@router.post("/api/admin/bank-sms/test-simulator")
async def test_sms_simulator(
    payload: TestSMSSimulatorRequest,
    admin: AdminUser = Depends(require_permission("cards")),
    db: AsyncSession = Depends(get_db),
):
    """
    Admin tool to paste any bank SMS, test parsing accuracy, and simulate order matching.
    """
    parsed = BankSMSParser.parse(payload.sms_text, payload.sender or "")

    # Try dry-run matching without committing
    match_result = await BankSMSService.process_incoming_sms(
        raw_text=payload.sms_text,
        sender=payload.sender or "",
        db=db,
        bot=None,  # Do not send Telegram alert during simulation
        dry_run=True,
    )

    return {"success": True, "parsed": parsed.to_dict(), "match_result": match_result}
