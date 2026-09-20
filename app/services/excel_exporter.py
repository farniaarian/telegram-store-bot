import io
from typing import List, Dict, Any
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from app.models.product import Product
from app.models.order import Order, OrderStatus
from app.models.card import BankCard

# Palette and Typography
HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
HEADER_FONT = Font(name="Tahoma", size=10, bold=True, color="FFFFFF")
DATA_FONT = Font(name="Tahoma", size=9)
BOLD_DATA_FONT = Font(name="Tahoma", size=9, bold=True)
SUB_ROW_FILL = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")

THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)

CENTER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
RIGHT_ALIGN = Alignment(horizontal="right", vertical="center", wrap_text=True)
LEFT_ALIGN = Alignment(horizontal="left", vertical="center")


def _format_sheet(ws, title: str, headers: List[str]):
    """Apply RTL view, Persian titles, styled headers and borders"""
    ws.title = title
    ws.views.sheetView[0].rightToLeft = True

    # Append header row
    ws.append(headers)
    ws.row_dimensions[1].height = 28

    for col_idx, _ in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = CENTER_ALIGN
        cell.border = THIN_BORDER


def _auto_fit_columns(ws, max_limit: int = 45):
    """Auto fit column widths based on content length with padding"""
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        max_len = 0
        for cell in col:
            val_str = str(cell.value or "")
            lines = val_str.split("\n")
            longest_line = max(lines, key=len) if lines else ""
            # Count multi-byte / non-ascii chars reasonably
            len_estimate = (
                len(longest_line) + sum(1 for c in longest_line if ord(c) > 127) * 0.3
            )
            if len_estimate > max_len:
                max_len = len_estimate

        ws.column_dimensions[col_letter].width = min(max(max_len + 3.5, 11), max_limit)


def _sanitize_cell_value(val: Any) -> Any:
    """Neutralize formula injection by escaping leading formula trigger characters."""
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + val
    return val


def _append_safe_row(ws, row: List[Any]):
    """Appends row with all values sanitized against Excel/CSV formula injection."""
    ws.append([_sanitize_cell_value(c) for c in row])


def export_products_to_excel(products: List[Product]) -> bytes:
    """
    Generate comprehensive Excel workbook for all products and their variations.
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    headers = [
        "کد محصول (ID)",
        "عنوان کالا",
        "نوع محصول",
        "شناسه والد",
        "دسته‌بندی",
        "برند",
        "برچسب‌ها",
        "قیمت پایه ($)",
        "قیمت ثابت (تومان)",
        "قیمت نهایی تک‌فروشی (تومان)",
        "سود اختصاصی (٪)",
        "کارمزد ثابت (تومان)",
        "قیمت عمده ($)",
        "قیمت عمده (تومان)",
        "حداقل تعداد عمده",
        "موجودی انبار",
        "آستانه هشدار کسری",
        "وضعیت فروشگاه",
        "وضعیت در کانال",
        "شناسه ووکامرس",
        "توضیحات",
        "تاریخ ثبت",
    ]

    _format_sheet(ws, "کاتالوگ و انبار محصولات", headers)

    current_row = 2
    for p in products:
        p_type_label = "متغیر (دارای مدل)" if p.is_variable else "ساده (واحد)"
        p_active_label = "فعال" if p.is_active else "غیرفعال"
        p_chan_label = (
            f"ارسال شده ({p.channel_posted_at.strftime('%Y/%m/%d')})"
            if p.is_channel_posted and p.channel_posted_at
            else ("ارسال شده" if p.is_channel_posted else "ارسال نشده")
        )
        cat_name = p.category.name if p.category else "عمومی"
        created_str = p.created_at.strftime("%Y/%m/%d %H:%M") if p.created_at else ""

        _append_safe_row(
            ws,
            [
                p.id,
                p.title,
                p_type_label,
                "—",
                cat_name,
                p.brand or "—",
                p.tags or "—",
                p.base_price_usd if p.base_price_usd else "—",
                p.fixed_price_irr if p.fixed_price_irr else "—",
                p.current_price_irr or 0,
                p.custom_margin_percent
                if p.custom_margin_percent is not None
                else "سراسری",
                p.custom_fixed_fee if p.custom_fixed_fee else "سراسری",
                p.wholesale_price_usd if p.wholesale_price_usd else "—",
                p.wholesale_price_irr if p.wholesale_price_irr else "—",
                p.min_wholesale_quantity or 1,
                p.total_stock if p.is_variable else (p.stock_quantity or 0),
                p.low_stock_threshold or 3,
                p_active_label,
                p_chan_label,
                p.wc_product_id or "—",
                p.description or "",
                created_str,
            ],
        )

        # Style main product row
        ws.row_dimensions[current_row].height = 22
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=current_row, column=col_idx)
            cell.font = DATA_FONT
            cell.border = THIN_BORDER
            cell.alignment = (
                RIGHT_ALIGN if col_idx in [2, 5, 6, 7, 21] else CENTER_ALIGN
            )

        current_row += 1

        # If variable, export each variation as a connected child row
        if p.is_variable and p.variations:
            for v in p.variations:
                v_active = "فعال" if v.is_active else "غیرفعال"
                _append_safe_row(
                    ws,
                    [
                        f"V-{v.id}",
                        f"↳ تنوع: {v.title}",
                        "تنوع / مشخصه",
                        p.id,
                        cat_name,
                        p.brand or "—",
                        "—",
                        v.base_price_usd if v.base_price_usd else "—",
                        v.fixed_price_irr if v.fixed_price_irr else "—",
                        v.current_price_irr or 0,
                        v.custom_margin_percent
                        if v.custom_margin_percent is not None
                        else "ارث‌بری",
                        v.custom_fixed_fee if v.custom_fixed_fee else "ارث‌بری",
                        v.wholesale_price_usd if v.wholesale_price_usd else "—",
                        v.wholesale_price_irr if v.wholesale_price_irr else "—",
                        v.min_wholesale_quantity or 1,
                        v.stock_quantity or 0,
                        p.low_stock_threshold or 3,
                        v_active,
                        p_chan_label,
                        v.wc_variation_id or "—",
                        "",
                        created_str,
                    ],
                )

                ws.row_dimensions[current_row].height = 20
                for col_idx in range(1, len(headers) + 1):
                    cell = ws.cell(row=current_row, column=col_idx)
                    cell.fill = SUB_ROW_FILL
                    cell.font = DATA_FONT
                    cell.border = THIN_BORDER
                    cell.alignment = (
                        RIGHT_ALIGN if col_idx in [2, 5, 6, 7, 21] else CENTER_ALIGN
                    )

                current_row += 1

    _auto_fit_columns(ws)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()


def export_orders_to_excel(orders: List[Order]) -> bytes:
    """
    Generate comprehensive Excel workbook for all orders and invoice details.
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    headers = [
        "شماره سفارش",
        "وضعیت سفارش",
        "شناسه تلگرام مشتری",
        "نام و گیرنده سفارش",
        "یوزرنیم تلگرام",
        "شماره تماس گیرنده",
        "شیوه تحویل",
        "کد رهگیری / مشخصات ارسال",
        "آدرس تحویل",
        "کد پستی",
        "خلاصه اقلام و تعداد",
        "تعداد کل اقلام",
        "نوع سفارش",
        "کد تخفیف",
        "مبلغ تخفیف (تومان)",
        "پرداخت از کیف‌پول (تومان)",
        "مبلغ نهایی فاکتور (تومان)",
        "واحد ارزی انتخابی",
        "مبلغ ارزی",
        "شیوه پرداخت",
        "کارت / حساب مقصد",
        "توضیحات مشتری",
        "یادداشت مدیر / انبار",
        "تاریخ ثبت سفارش",
        "تاریخ ارسال / تحویل",
    ]

    _format_sheet(ws, "گزارش جامع سفارشات", headers)

    # Delivery type translation mapping
    delivery_names = {
        "POST": "📮 پست پیشتاز",
        "COURIER": "🛵 پیک موتوری / شهری",
        "IN_PERSON": "🏬 تحویل حضوری",
        "CUSTOM": "📦 اختصاصی",
    }

    current_row = 2
    for o in orders:
        # Status Persian title
        status_enum = getattr(OrderStatus, o.status, None)
        status_fa = status_enum.fa_title if status_enum else o.status

        # Delivery type
        del_type = delivery_names.get(o.delivery_type, o.delivery_type or "پست پیشتاز")

        # Tracking code or courier details
        tracking_info = []
        if o.tracking_code:
            tracking_info.append(f"کد رهگیری: {o.tracking_code}")
        if o.courier_name:
            tracking_info.append(f"پیک: {o.courier_name}")
        if o.courier_phone:
            tracking_info.append(f"تماس پیک: {o.courier_phone}")
        if o.pickup_address:
            tracking_info.append(f"محل تحویل: {o.pickup_address}")
        tracking_str = " | ".join(tracking_info) if tracking_info else "—"

        # Items summary
        items_summary = []
        total_items_count = 0
        if o.items:
            for item in o.items:
                total_items_count += item.quantity
                v_title = f" ({item.variation_title})" if item.variation_title else ""
                items_summary.append(
                    f"{item.quantity} × {item.product_title}{v_title} ({item.unit_price_irr:,.0f} ت)"
                )
        items_str = "\n".join(items_summary) if items_summary else "—"

        # Bank Card info
        card_info = "—"
        if o.bank_card:
            card_info = f"{o.bank_card.bank_name or ''} - {o.bank_card.card_number} ({o.bank_card.cardholder_name or ''})"
        elif o.payment_account_identifier:
            card_info = o.payment_account_identifier

        # Customer username and telegram ID
        tg_id = o.user.telegram_id if o.user else "—"
        tg_user = f"@{o.user.username}" if (o.user and o.user.username) else "—"

        created_str = o.created_at.strftime("%Y/%m/%d %H:%M") if o.created_at else ""
        shipped_str = o.shipped_at.strftime("%Y/%m/%d %H:%M") if o.shipped_at else "—"

        _append_safe_row(
            ws,
            [
                o.order_number,
                status_fa,
                tg_id,
                o.shipping_full_name or (o.user.full_name if o.user else "—"),
                tg_user,
                o.shipping_phone or (o.user.phone_number if o.user else "—"),
                del_type,
                tracking_str,
                o.shipping_address or (o.user.address if o.user else "—"),
                o.shipping_postal_code or (o.user.postal_code if o.user else "—"),
                items_str,
                total_items_count,
                "عمده‌فروشی" if o.is_wholesale else "تک‌فروشی",
                o.coupon_code or "—",
                o.discount_amount_irr or 0,
                o.wallet_paid_amount_irr or 0,
                o.total_amount_irr or 0,
                o.currency or "IRT",
                f"{o.total_amount_currency:.2f}" if o.total_amount_currency else "—",
                o.payment_gateway_type or "کارت به کارت",
                card_info,
                o.customer_notes or "—",
                o.admin_notes or (o.shipping_note or "—"),
                created_str,
                shipped_str,
            ],
        )

        ws.row_dimensions[current_row].height = max(24, len(items_summary) * 16)
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=current_row, column=col_idx)
            cell.font = DATA_FONT
            cell.border = THIN_BORDER
            cell.alignment = (
                RIGHT_ALIGN if col_idx in [4, 8, 9, 11, 21, 22, 23] else CENTER_ALIGN
            )

        current_row += 1

    _auto_fit_columns(ws, max_limit=55)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()


def export_users_to_excel(users_data: List[Dict[str, Any]]) -> bytes:
    """
    Generate comprehensive Excel workbook for registered customers, wallet balances and spending.
    users_data is a list of dicts: {"user": User, "orders_count": int, "total_spend_irr": int}
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    headers = [
        "شناسه کاربر (ID)",
        "شناسه عددی تلگرام",
        "نام و نام خانوادگی",
        "یوزرنیم تلگرام",
        "شماره تماس",
        "نوع مشتری",
        "موجودی کیف پول (تومان)",
        "امتیاز وفاداری",
        "واحد پولی ترجیحی",
        "تعداد کل سفارشات",
        "مجموع خرید موفق (تومان)",
        "آدرس ثبت شده",
        "کد پستی",
        "کد معرف اختصاصی",
        "شناسه دعوت‌کننده (معرف)",
        "وضعیت حساب",
        "تاریخ عضویت",
    ]

    _format_sheet(ws, "لیست مشتریان و اعضا", headers)

    current_row = 2
    for item in users_data:
        u = item["user"]
        role_label = "همکار (عمده‌فروش)" if u.is_wholesale else "مشتری عادی"
        status_label = "⛔ مسدود" if u.is_blocked else "✅ فعال"
        tg_user = f"@{u.username}" if u.username else "—"
        created_str = u.created_at.strftime("%Y/%m/%d %H:%M") if u.created_at else ""

        _append_safe_row(
            ws,
            [
                u.id,
                u.telegram_id,
                u.full_name or "—",
                tg_user,
                u.phone_number or "—",
                role_label,
                u.wallet_balance_irr or 0,
                u.loyalty_points or 0,
                u.preferred_currency or "IRT",
                item.get("orders_count", 0),
                item.get("total_spend_irr", 0),
                u.address or "—",
                u.postal_code or "—",
                u.referral_code or "—",
                u.referrer_id or "—",
                status_label,
                created_str,
            ],
        )

        ws.row_dimensions[current_row].height = 22
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=current_row, column=col_idx)
            cell.font = DATA_FONT
            cell.border = THIN_BORDER
            cell.alignment = RIGHT_ALIGN if col_idx in [3, 11] else CENTER_ALIGN

        current_row += 1

    _auto_fit_columns(ws, max_limit=45)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()


def export_cards_to_excel(cards: List[BankCard]) -> bytes:
    """
    Generate Excel workbook for configured payment accounts, bank cards and rotation usage.
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    headers = [
        "شناسه",
        "نوع حساب / درگاه",
        "واحد پول",
        "شماره کارت / آدرس حساب",
        "نام بانک / شبکه",
        "نام دارنده حساب",
        "شماره شبا / IBAN",
        "تعداد تراکنش واریزی",
        "آیدی تلگرام مسئول حساب",
        "وضعیت",
        "راهنمای پرداخت",
        "آخرین استفاده",
    ]

    _format_sheet(ws, "حساب‌ها و روش‌های پرداخت", headers)

    current_row = 2
    for c in cards:
        active_label = "فعال در چرخه" if c.is_active else "غیرفعال"
        last_used = c.last_used_at.strftime("%Y/%m/%d %H:%M") if c.last_used_at else "—"

        _append_safe_row(
            ws,
            [
                c.id,
                c.gateway_title_fa
                if hasattr(c, "gateway_title_fa")
                else (c.gateway_type or "IRANIAN_CARD"),
                c.currency or "IRT",
                c.card_number,
                c.bank_name or "—",
                c.cardholder_name or "—",
                c.iban or "—",
                c.usage_count or 0,
                c.assigned_telegram_user or "—",
                active_label,
                c.instructions or "—",
                last_used,
            ],
        )

        ws.row_dimensions[current_row].height = 22
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=current_row, column=col_idx)
            cell.font = DATA_FONT
            cell.border = THIN_BORDER
            cell.alignment = RIGHT_ALIGN if col_idx in [4, 6, 11] else CENTER_ALIGN

        current_row += 1

    _auto_fit_columns(ws)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()
