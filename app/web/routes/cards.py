from datetime import datetime
from fastapi import APIRouter, Request, Depends, Form, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional

from app.database import get_db
from app.models.card import BankCard
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.services.excel_exporter import export_cards_to_excel
from app.config import settings

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


@router.get("/cards", response_class=HTMLResponse)
async def cards_list(
    request: Request,
    category: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("cards")),
    db: AsyncSession = Depends(get_db),
):
    query = select(BankCard).order_by(BankCard.gateway_type, BankCard.id)
    if category and category != "ALL":
        query = (
            select(BankCard)
            .where(BankCard.gateway_type == category)
            .order_by(BankCard.id)
        )

    res = await db.execute(query)
    cards = res.scalars().all()

    # Get counts for all categories
    all_res = await db.execute(select(BankCard))
    all_cards = all_res.scalars().all()
    counts = {
        "ALL": len(all_cards),
        "IRANIAN_CARD": sum(1 for c in all_cards if c.gateway_type == "IRANIAN_CARD"),
        "CRYPTO_WALLET": sum(1 for c in all_cards if c.gateway_type == "CRYPTO_WALLET"),
        "PAYPAL": sum(1 for c in all_cards if c.gateway_type == "PAYPAL"),
        "VISA": sum(1 for c in all_cards if c.gateway_type == "VISA"),
        "MASTERCARD": sum(1 for c in all_cards if c.gateway_type == "MASTERCARD"),
    }

    return templates.TemplateResponse(
        request=request,
        name="cards.html",
        context={
            "active_page": "cards",
            "current_admin": admin,
            "cards": cards,
            "selected_category": category or "ALL",
            "counts": counts,
            "bank_sms_webhook_url": f"{str(request.base_url).rstrip('/')}/api/payments/bank-sms-webhook",
            "bank_sms_secret": settings.BANK_SMS_WEBHOOK_SECRET,
            "bank_sms_enabled": getattr(settings, "BANK_SMS_AUTO_VERIFY_ENABLED", True),
        },
    )


@router.get("/cards/export")
async def export_cards_excel(
    category: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("cards")),
    db: AsyncSession = Depends(get_db),
):
    """Generate and download payment accounts and bank cards list in Excel format"""
    query = select(BankCard).order_by(BankCard.gateway_type, BankCard.id)
    if category and category != "ALL":
        query = (
            select(BankCard)
            .where(BankCard.gateway_type == category)
            .order_by(BankCard.id)
        )

    query = query.execution_options(yield_per=1000)
    res = await db.stream_scalars(query)

    cards = []
    async for partition in res.partitions(100):
        cards.extend(partition)

    excel_bytes = export_cards_to_excel(cards)
    suffix = f"_{category.lower()}" if category and category != "ALL" else ""
    filename = f"payment_cards{suffix}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/cards/add")
async def add_bank_card(
    bank_name: str = Form(...),
    cardholder_name: str = Form(...),
    card_number: str = Form(...),
    gateway_type: str = Form("IRANIAN_CARD"),
    currency: str = Form("IRT"),
    iban: Optional[str] = Form(None),
    instructions: Optional[str] = Form(None),
    assigned_telegram_user: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("cards")),
    db: AsyncSession = Depends(get_db),
):
    clean_val = card_number.strip()
    if gateway_type not in ["PAYPAL", "CRYPTO_WALLET"]:
        digits = "".join(filter(str.isdigit, clean_val))
        if len(digits) == 16:
            clean_val = digits

    clean_tg = assigned_telegram_user.strip() if assigned_telegram_user else None
    if (
        clean_tg
        and not clean_tg.startswith("@")
        and not clean_tg.isdigit()
        and " " not in clean_tg
    ):
        clean_tg = f"@{clean_tg}"

    account = BankCard(
        gateway_type=gateway_type,
        currency=currency,
        bank_name=bank_name.strip(),
        cardholder_name=cardholder_name.strip(),
        card_number=clean_val,
        iban=iban.strip() if iban else None,
        instructions=instructions.strip() if instructions else None,
        assigned_telegram_user=clean_tg,
        is_active=True,
        usage_count=0,
    )
    db.add(account)
    await db.commit()

    return RedirectResponse(
        f"/admin/cards?category={gateway_type}", status_code=status.HTTP_302_FOUND
    )


@router.post("/cards/{card_id}/edit")
async def edit_bank_card(
    card_id: int,
    bank_name: str = Form(...),
    cardholder_name: str = Form(...),
    card_number: str = Form(...),
    gateway_type: str = Form("IRANIAN_CARD"),
    currency: str = Form("IRT"),
    iban: Optional[str] = Form(None),
    instructions: Optional[str] = Form(None),
    assigned_telegram_user: Optional[str] = Form(None),
    is_active: Optional[bool] = Form(True),
    admin: AdminUser = Depends(require_permission("cards")),
    db: AsyncSession = Depends(get_db),
):
    card = await db.get(BankCard, card_id)
    if not card:
        return RedirectResponse("/admin/cards", status_code=status.HTTP_302_FOUND)

    clean_val = card_number.strip()
    if gateway_type not in ["PAYPAL", "CRYPTO_WALLET"]:
        digits = "".join(filter(str.isdigit, clean_val))
        if len(digits) == 16:
            clean_val = digits

    clean_tg = assigned_telegram_user.strip() if assigned_telegram_user else None
    if (
        clean_tg
        and not clean_tg.startswith("@")
        and not clean_tg.isdigit()
        and " " not in clean_tg
    ):
        clean_tg = f"@{clean_tg}"

    card.bank_name = bank_name.strip()
    card.cardholder_name = cardholder_name.strip()
    card.card_number = clean_val
    card.gateway_type = gateway_type
    card.currency = currency
    card.iban = iban.strip() if iban else None
    card.instructions = instructions.strip() if instructions else None
    card.assigned_telegram_user = clean_tg
    card.is_active = bool(is_active)
    await db.commit()

    return RedirectResponse(
        f"/admin/cards?category={gateway_type}", status_code=status.HTTP_302_FOUND
    )


@router.post("/cards/{card_id}/toggle")
async def toggle_bank_card(
    card_id: int,
    admin: AdminUser = Depends(require_permission("cards")),
    db: AsyncSession = Depends(get_db),
):
    card = await db.get(BankCard, card_id)
    if card:
        card.is_active = not card.is_active
        await db.commit()
    return RedirectResponse("/admin/cards", status_code=status.HTTP_302_FOUND)


@router.post("/cards/{card_id}/delete")
async def delete_bank_card(
    card_id: int,
    admin: AdminUser = Depends(require_permission("cards")),
    db: AsyncSession = Depends(get_db),
):
    card = await db.get(BankCard, card_id)
    if card:
        await db.delete(card)
        await db.commit()
    return RedirectResponse("/admin/cards", status_code=status.HTTP_302_FOUND)
