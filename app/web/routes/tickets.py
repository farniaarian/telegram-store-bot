from fastapi import APIRouter, Request, Depends, Form, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional
import html

from app.database import get_db
from app.models.ticket import Ticket, TicketMessage, TicketStatus, TicketSenderType
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.bot.bot_instance import bot

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


@router.get("/tickets", response_class=HTMLResponse)
async def list_tickets(
    request: Request,
    status_filter: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("dashboard")),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(Ticket)
        .options(selectinload(Ticket.user))
        .order_by(desc(Ticket.updated_at))
    )
    if status_filter in ["OPEN", "CLOSED"]:
        query = query.where(Ticket.status == status_filter)

    res = await db.execute(query)
    tickets = res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="tickets.html",
        context={
            "active_page": "tickets",
            "current_admin": admin,
            "tickets": tickets,
            "status_filter": status_filter or "",
        },
    )


@router.get("/tickets/{ticket_id}", response_class=HTMLResponse)
async def view_ticket(
    request: Request,
    ticket_id: int,
    admin: AdminUser = Depends(require_permission("dashboard")),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Ticket)
        .options(selectinload(Ticket.user), selectinload(Ticket.messages))
        .where(Ticket.id == ticket_id)
    )
    ticket = res.scalar_one_or_none()

    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت پیدا نشد")

    # Sort messages chronologically
    messages = sorted(ticket.messages, key=lambda m: m.created_at)

    return templates.TemplateResponse(
        request=request,
        name="ticket_detail.html",
        context={
            "active_page": "tickets",
            "current_admin": admin,
            "ticket": ticket,
            "messages": messages,
        },
    )


@router.post("/tickets/{ticket_id}/reply")
async def reply_ticket(
    ticket_id: int,
    message: str = Form(...),
    close_ticket: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("dashboard")),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Ticket).options(selectinload(Ticket.user)).where(Ticket.id == ticket_id)
    )
    ticket = res.scalar_one_or_none()

    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت پیدا نشد")

    new_msg = TicketMessage(
        ticket_id=ticket.id,
        sender_type=TicketSenderType.ADMIN.value,
        sender_admin_name=admin.full_name or admin.username,
        message=message.strip(),
    )
    db.add(new_msg)

    if close_ticket:
        ticket.status = TicketStatus.CLOSED.value
    else:
        ticket.status = TicketStatus.OPEN.value

    await db.commit()

    # Notify User via Bot
    try:
        tg_id = ticket.user.telegram_id
        if tg_id:
            safe_subj = html.escape(ticket.subject or "")
            await bot.send_message(
                chat_id=tg_id,
                text=f"✉️ <b>پاسخ جدید به تیکت شما</b>\n\nموضوع: {safe_subj}\n\nجهت مشاهده و پاسخ به مینی‌اپ مراجعه کنید.",
                parse_mode="HTML",
            )
    except Exception as e:
        import logging

        logging.getLogger("store_bot.tickets").warning(
            f"Could not notify user {tg_id}: {e}"
        )

    return RedirectResponse(
        url=f"/admin/tickets/{ticket_id}", status_code=status.HTTP_302_FOUND
    )
