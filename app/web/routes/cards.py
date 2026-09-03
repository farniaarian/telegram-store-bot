from fastapi import APIRouter, Request, Depends, Form, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional

from app.database import get_db
from app.models.card import BankCard
from app.web.auth import require_admin

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

@router.get("/cards", response_class=HTMLResponse)
async def cards_list(
    request: Request,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    res = await db.execute(select(BankCard).order_by(BankCard.id))
    cards = res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="cards.html",
        context={
            "active_page": "cards",
            "cards": cards,
        }
    )

@router.post("/cards/add")
async def add_bank_card(
    bank_name: str = Form(...),
    cardholder_name: str = Form(...),
    card_number: str = Form(...),
    iban: Optional[str] = Form(None),
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    clean_digits = "".join(filter(str.isdigit, card_number))
    card = BankCard(
        bank_name=bank_name.strip(),
        cardholder_name=cardholder_name.strip(),
        card_number=clean_digits or card_number.strip(),
        iban=iban.strip() if iban else None,
        is_active=True,
        usage_count=0
    )
    db.add(card)
    await db.commit()

    return RedirectResponse("/admin/cards", status_code=status.HTTP_302_FOUND)

@router.post("/cards/{card_id}/toggle")
async def toggle_bank_card(
    card_id: int,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    card = await db.get(BankCard, card_id)
    if card:
        card.is_active = not card.is_active
        await db.commit()
    return RedirectResponse("/admin/cards", status_code=status.HTTP_302_FOUND)

@router.post("/cards/{card_id}/delete")
async def delete_bank_card(
    card_id: int,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    card = await db.get(BankCard, card_id)
    if card:
        await db.delete(card)
        await db.commit()
    return RedirectResponse("/admin/cards", status_code=status.HTTP_302_FOUND)
