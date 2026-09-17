import json
import html
import logging
from fastapi import APIRouter, Request, Depends, HTTPException, status
from fastapi.responses import JSONResponse, HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.crypto_gateway import CryptoGatewayService
from app.bot.bot_instance import bot

logger = logging.getLogger("store_bot.crypto_payments")
router = APIRouter(prefix="/api/crypto", tags=["crypto_payments"])


@router.post("/webhook/{provider}")
async def crypto_webhook(
    provider: str, request: Request, db: AsyncSession = Depends(get_db)
):
    """
    Unified Webhook handler for automated crypto gateways (OxaPay, NowPayments).
    Verifies cryptographic HMAC signature before processing order state change.
    """
    raw_body = await request.body()
    headers = dict(request.headers)

    # 1. Verify HMAC Signature
    is_valid = CryptoGatewayService.verify_webhook_signature(
        provider, raw_body, headers
    )
    if not is_valid:
        logger.warning(
            f"Unauthorized {provider} webhook attempt: invalid HMAC signature."
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid webhook cryptographic signature",
        )

    # 2. Parse payload
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as e:
        logger.error(f"Failed to decode {provider} webhook JSON: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Malformed JSON payload"
        )

    # 3. Process order approval
    result = await CryptoGatewayService.process_webhook_payment(
        db=db, payload=payload, provider=provider, bot=bot
    )

    return JSONResponse(content=result)


@router.get("/callback/success", response_class=HTMLResponse)
async def crypto_payment_success(order_id: str = ""):
    """
    User return landing page after completing crypto payment on hosted gateway page.
    """
    safe_order_id = html.escape(str(order_id).strip())[:64]
    return HTMLResponse(
        content=f"""
    <!DOCTYPE html>
    <html lang="fa" dir="rtl">
    <head>
        <meta charset="UTF-8">
        <title>پرداخت رمزارز با موفقیت انجام شد</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body {{
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                background-color: #0f172a;
                color: #f8fafc;
                display: flex;
                align-items: center;
                justify-content: center;
                min-height: 100vh;
                margin: 0;
                padding: 1rem;
            }}
            .card {{
                background: #1e293b;
                border: 1px solid #334155;
                border-radius: 1rem;
                padding: 2.5rem;
                max-width: 480px;
                text-align: center;
                box-shadow: 0 10px 25px rgba(0,0,0,0.5);
            }}
            .icon {{ font-size: 3.5rem; margin-bottom: 1rem; }}
            h1 {{ font-size: 1.4rem; color: #10b981; margin-bottom: 0.5rem; }}
            p {{ color: #94a3b8; font-size: 0.95rem; line-height: 1.6; }}
            .btn {{
                display: inline-block;
                margin-top: 1.5rem;
                background: #3b82f6;
                color: #fff;
                text-decoration: none;
                padding: 0.75rem 1.5rem;
                border-radius: 0.5rem;
                font-weight: 600;
            }}
        </style>
    </head>
    <body>
        <div class="card">
            <div class="icon">💎</div>
            <h1>پرداخت رمزارز دریافت شد</h1>
            <p>
                تراکنش شما با موفقیت در شبکه ثبت شد. به محض تایید تاییدیه در بلاک‌چین، وضعیت سفارش شما به صورت خودکار تایید شده و پیام اطلاع‌رسانی در تلگرام برای شما ارسال خواهد شد.
            </p>
            {f'<p>شناسه سفارش: <b>{safe_order_id}</b></p>' if safe_order_id else ''}
            <a href="tg://resolve" class="btn">بازگشت به ربات تلگرام</a>
        </div>
    </body>
    </html>
    """
    )
