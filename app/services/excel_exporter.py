import io
import os
import logging
from typing import List, Dict, Any, Optional
from pathlib import Path
try:
    from PIL import Image as PILImage
except ImportError:
    PILImage = None  # type: ignore
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.drawing.image import Image as OpenpyxlImage

from app.models.product import Product
from app.models.order import Order, OrderStatus
from app.models.card import BankCard
from app.config import BASE_DIR, settings

logger = logging.getLogger("store_bot.excel_exporter")


def resolve_product_image_path(image_url: Optional[str]) -> Optional[Path]:
    """Resolves local filepath for a given product image_url string safely."""
    if not image_url or not str(image_url).strip():
        return None
    raw = str(image_url).strip()
    if raw in ("—", "-", "None", "null"):
        return None

    # Guard: Linux/Unix max filename length is 255 bytes
    try:
        clean = raw.split("?")[0].split("#")[0]
        filename = os.path.basename(clean)
        if not filename or len(filename.encode("utf-8")) > 255:
            return None
    except Exception:
        return None

    # 1. Direct path check
    try:
        p = Path(raw)
        if p.is_file():
            return p
    except (OSError, Exception):
        pass

    # 2. Check in settings.UPLOAD_DIR / "products" / filename
    try:
        cand1 = settings.UPLOAD_DIR / "products" / filename
        if cand1.is_file():
            return cand1
    except (OSError, Exception):
        pass

    # 3. Check in settings.UPLOAD_DIR / filename
    try:
        cand2 = settings.UPLOAD_DIR / filename
        if cand2.is_file():
            return cand2
    except (OSError, Exception):
        pass

    # 4. Check in BASE_DIR / relative_path (e.g. app/web/static/... or uploads/...)
    try:
        if raw.startswith("/"):
            cand3 = BASE_DIR / raw.lstrip("/")
            if cand3.is_file():
                return cand3
            cand4 = BASE_DIR / "app" / "web" / raw.lstrip("/")
            if cand4.is_file():
                return cand4
    except (OSError, Exception):
        pass

    return None


def _generate_excel_thumbnail(
    img_path: Path, max_size: int = 42
) -> Optional[io.BytesIO]:
    """Generates an in-memory PNG thumbnail preserving aspect ratio."""
    if PILImage is None:
        return None
    try:
        with PILImage.open(img_path) as im:
            if im.mode in ("CMYK", "P"):
                im = im.convert("RGBA")
            im.thumbnail((max_size, max_size), PILImage.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            buf.seek(0)
            return buf
    except Exception as e:
        logger.warning(f"Failed to generate Excel thumbnail for {img_path}: {e}")
        return None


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
        max_len: float = 0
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


PRODUCT_EXPORT_COLUMNS: Dict[str, Dict[str, Any]] = {
    "id": {
        "title": "کد محصول (ID)",
        "align": "center",
        "getter": lambda p: p.id,
        "var_getter": lambda v, p: f"V-{v.id}",
    },
    "image_preview": {
        "title": "تصویر شاخص",
        "align": "center",
        "getter": lambda p: "",
        "var_getter": lambda v, p: "",
    },
    "title": {
        "title": "عنوان کالا",
        "align": "right",
        "getter": lambda p: p.title,
        "var_getter": lambda v, p: f"↳ تنوع: {v.title}",
    },
    "type": {
        "title": "نوع محصول",
        "align": "center",
        "getter": lambda p: "متغیر (دارای مدل)" if p.is_variable else "ساده (واحد)",
        "var_getter": lambda v, p: "تنوع / مشخصه",
    },
    "parent_id": {
        "title": "شناسه والد",
        "align": "center",
        "getter": lambda p: "—",
        "var_getter": lambda v, p: p.id,
    },
    "category": {
        "title": "دسته‌بندی",
        "align": "right",
        "getter": lambda p: p.category.name if p.category else "عمومی",
        "var_getter": lambda v, p: p.category.name if p.category else "عمومی",
    },
    "brand": {
        "title": "برند",
        "align": "right",
        "getter": lambda p: p.brand or "—",
        "var_getter": lambda v, p: p.brand or "—",
    },
    "tags": {
        "title": "برچسب‌ها",
        "align": "right",
        "getter": lambda p: p.tags or "—",
        "var_getter": lambda v, p: "—",
    },
    "base_price_usd": {
        "title": "قیمت پایه ($)",
        "align": "center",
        "getter": lambda p: p.base_price_usd if p.base_price_usd else "—",
        "var_getter": lambda v, p: v.base_price_usd if v.base_price_usd else "—",
    },
    "fixed_price_irr": {
        "title": "قیمت ثابت (تومان)",
        "align": "center",
        "getter": lambda p: p.fixed_price_irr if p.fixed_price_irr else "—",
        "var_getter": lambda v, p: v.fixed_price_irr if v.fixed_price_irr else "—",
    },
    "current_price_irr": {
        "title": "قیمت نهایی تک‌فروشی (تومان)",
        "align": "center",
        "getter": lambda p: p.current_price_irr or 0,
        "var_getter": lambda v, p: v.current_price_irr or 0,
    },
    "custom_margin": {
        "title": "سود اختصاصی (٪)",
        "align": "center",
        "getter": lambda p: (
            p.custom_margin_percent if p.custom_margin_percent is not None else "سراسری"
        ),
        "var_getter": lambda v, p: (
            v.custom_margin_percent if v.custom_margin_percent is not None else "ارث‌بری"
        ),
    },
    "custom_fee": {
        "title": "کارمزد ثابت (تومان)",
        "align": "center",
        "getter": lambda p: p.custom_fixed_fee if p.custom_fixed_fee else "سراسری",
        "var_getter": lambda v, p: v.custom_fixed_fee
        if v.custom_fixed_fee
        else "ارث‌بری",
    },
    "wholesale_price_usd": {
        "title": "قیمت عمده ($)",
        "align": "center",
        "getter": lambda p: p.wholesale_price_usd if p.wholesale_price_usd else "—",
        "var_getter": lambda v, p: v.wholesale_price_usd
        if v.wholesale_price_usd
        else "—",
    },
    "wholesale_price_irr": {
        "title": "قیمت عمده (تومان)",
        "align": "center",
        "getter": lambda p: p.wholesale_price_irr if p.wholesale_price_irr else "—",
        "var_getter": lambda v, p: v.wholesale_price_irr
        if v.wholesale_price_irr
        else "—",
    },
    "min_wholesale_quantity": {
        "title": "حداقل تعداد عمده",
        "align": "center",
        "getter": lambda p: p.min_wholesale_quantity or 1,
        "var_getter": lambda v, p: v.min_wholesale_quantity or 1,
    },
    "stock_quantity": {
        "title": "موجودی انبار",
        "align": "center",
        "getter": lambda p: p.total_stock if p.is_variable else (p.stock_quantity or 0),
        "var_getter": lambda v, p: v.stock_quantity or 0,
    },
    "low_stock_threshold": {
        "title": "آستانه هشدار کسری",
        "align": "center",
        "getter": lambda p: p.low_stock_threshold or 3,
        "var_getter": lambda v, p: p.low_stock_threshold or 3,
    },
    "is_active": {
        "title": "وضعیت فروشگاه",
        "align": "center",
        "getter": lambda p: "فعال" if p.is_active else "غیرفعال",
        "var_getter": lambda v, p: "فعال" if v.is_active else "غیرفعال",
    },
    "channel_status": {
        "title": "وضعیت در کانال",
        "align": "center",
        "getter": lambda p: (
            f"ارسال شده ({p.channel_posted_at.strftime('%Y/%m/%d')})"
            if p.is_channel_posted and p.channel_posted_at
            else ("ارسال شده" if p.is_channel_posted else "ارسال نشده")
        ),
        "var_getter": lambda v, p: (
            f"ارسال شده ({p.channel_posted_at.strftime('%Y/%m/%d')})"
            if p.is_channel_posted and p.channel_posted_at
            else ("ارسال شده" if p.is_channel_posted else "ارسال نشده")
        ),
    },
    "wc_product_id": {
        "title": "شناسه ووکامرس",
        "align": "center",
        "getter": lambda p: p.wc_product_id or "—",
        "var_getter": lambda v, p: v.wc_variation_id or "—",
    },
    "description": {
        "title": "توضیحات",
        "align": "right",
        "getter": lambda p: p.description or "",
        "var_getter": lambda v, p: "",
    },
    "image_url": {
        "title": "آدرس تصویر",
        "align": "left",
        "getter": lambda p: p.image_url or "",
        "var_getter": lambda v, p: "",
    },
    "created_at": {
        "title": "تاریخ ثبت",
        "align": "center",
        "getter": lambda p: p.created_at.strftime("%Y/%m/%d %H:%M")
        if p.created_at
        else "",
        "var_getter": lambda v, p: p.created_at.strftime("%Y/%m/%d %H:%M")
        if p.created_at
        else "",
    },
}


def export_products_to_excel(
    products: List[Product], selected_columns: Optional[List[str]] = None
) -> bytes:
    """
    Generate comprehensive Excel workbook for all products and their variations
    supporting dynamic column selection and embedded thumbnails.
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    valid_keys = (
        [k for k in selected_columns if k in PRODUCT_EXPORT_COLUMNS]
        if selected_columns
        else []
    )
    if not valid_keys:
        valid_keys = list(PRODUCT_EXPORT_COLUMNS.keys())

    headers: List[str] = [str(PRODUCT_EXPORT_COLUMNS[k]["title"]) for k in valid_keys]
    _format_sheet(ws, "کاتالوگ و انبار محصولات", headers)

    has_img_preview = "image_preview" in valid_keys
    img_col_letter = None
    if has_img_preview:
        img_col_idx = valid_keys.index("image_preview") + 1
        img_col_letter = get_column_letter(img_col_idx)

    # Keep buffers in scope until workbook is saved
    img_buffers: List[io.BytesIO] = []

    current_row = 2
    for p in products:
        row_data = [PRODUCT_EXPORT_COLUMNS[k]["getter"](p) for k in valid_keys]
        _append_safe_row(ws, row_data)

        # Handle image preview embedding
        has_image = False
        if has_img_preview and p.image_url:
            img_path = resolve_product_image_path(p.image_url)
            if img_path:
                thumb_buf = _generate_excel_thumbnail(img_path, max_size=42)
                if thumb_buf:
                    img_buffers.append(thumb_buf)
                    try:
                        openpyxl_img = OpenpyxlImage(thumb_buf)
                        ws.add_image(openpyxl_img, f"{img_col_letter}{current_row}")
                        has_image = True
                    except Exception as e:
                        logger.warning(f"Could not attach image to Excel cell: {e}")

        # Style main product row
        ws.row_dimensions[current_row].height = (
            44 if (has_img_preview and has_image) else (36 if has_img_preview else 22)
        )
        for col_idx, k in enumerate(valid_keys, 1):
            cell = ws.cell(row=current_row, column=col_idx)
            cell.font = DATA_FONT
            cell.border = THIN_BORDER
            align_val = PRODUCT_EXPORT_COLUMNS[k]["align"]
            cell.alignment = (
                RIGHT_ALIGN
                if align_val == "right"
                else (LEFT_ALIGN if align_val == "left" else CENTER_ALIGN)
            )

        current_row += 1

        # If variable, export each variation as a connected child row
        if p.is_variable and p.variations:
            for v in p.variations:
                v_row_data = [
                    PRODUCT_EXPORT_COLUMNS[k]["var_getter"](v, p) for k in valid_keys
                ]
                _append_safe_row(ws, v_row_data)

                ws.row_dimensions[current_row].height = 20
                for col_idx, k in enumerate(valid_keys, 1):
                    cell = ws.cell(row=current_row, column=col_idx)
                    cell.fill = SUB_ROW_FILL
                    cell.font = DATA_FONT
                    cell.border = THIN_BORDER
                    align_val = PRODUCT_EXPORT_COLUMNS[k]["align"]
                    cell.alignment = (
                        RIGHT_ALIGN
                        if align_val == "right"
                        else (LEFT_ALIGN if align_val == "left" else CENTER_ALIGN)
                    )

                current_row += 1

    _auto_fit_columns(ws)

    # If image preview column is present, set fixed suitable width
    if has_img_preview and img_col_letter:
        ws.column_dimensions[img_col_letter].width = 12

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()


def _get_order_status_fa(o: Order) -> str:
    status_enum = getattr(OrderStatus, o.status, None)
    return status_enum.fa_title if status_enum else (o.status or "—")


def _get_order_delivery_name(o: Order) -> str:
    delivery_names = {
        "POST": "📮 پست پیشتاز",
        "COURIER": "🛵 پیک موتوری / شهری",
        "IN_PERSON": "🏬 تحویل حضوری",
        "CUSTOM": "📦 اختصاصی",
    }
    return delivery_names.get(o.delivery_type, o.delivery_type or "پست پیشتاز")


def _get_order_tracking_info(o: Order) -> str:
    tracking_info = []
    if o.tracking_code:
        tracking_info.append(f"کد رهگیری: {o.tracking_code}")
    if o.courier_name:
        tracking_info.append(f"پیک: {o.courier_name}")
    if o.courier_phone:
        tracking_info.append(f"تماس پیک: {o.courier_phone}")
    if o.pickup_address:
        tracking_info.append(f"محل تحویل: {o.pickup_address}")
    return " | ".join(tracking_info) if tracking_info else "—"


def _get_order_items_summary(o: Order) -> str:
    if not o.items:
        return "—"
    items_summary = []
    for item in o.items:
        v_title = f" ({item.variation_title})" if item.variation_title else ""
        items_summary.append(
            f"{item.quantity} × {item.product_title}{v_title} ({item.unit_price_irr:,.0f} ت)"
        )
    return "\n".join(items_summary)


def _get_order_items_count(o: Order) -> int:
    return sum(item.quantity for item in o.items) if o.items else 0


def _get_order_bank_card(o: Order) -> str:
    if o.bank_card:
        return f"{o.bank_card.bank_name or ''} - {o.bank_card.card_number} ({o.bank_card.cardholder_name or ''})"
    elif o.payment_account_identifier:
        return o.payment_account_identifier
    return "—"


ORDER_EXPORT_COLUMNS: Dict[str, Dict[str, Any]] = {
    "order_number": {
        "title": "شماره سفارش",
        "align": "center",
        "getter": lambda o: o.order_number,
    },
    "created_at": {
        "title": "تاریخ ثبت سفارش",
        "align": "center",
        "getter": lambda o: o.created_at.strftime("%Y/%m/%d %H:%M") if o.created_at else "—",
    },
    "status": {
        "title": "وضعیت سفارش",
        "align": "center",
        "getter": _get_order_status_fa,
    },
    "order_type": {
        "title": "نوع سفارش",
        "align": "center",
        "getter": lambda o: "عمده‌فروشی" if o.is_wholesale else "تک‌فروشی",
    },
    "customer_name": {
        "title": "نام و گیرنده سفارش",
        "align": "right",
        "getter": lambda o: o.shipping_full_name or (o.user.full_name if o.user else "—"),
    },
    "customer_phone": {
        "title": "شماره تماس گیرنده",
        "align": "center",
        "getter": lambda o: o.shipping_phone or (o.user.phone_number if o.user else "—"),
    },
    "telegram_id": {
        "title": "شناسه تلگرام مشتری",
        "align": "center",
        "getter": lambda o: str(o.user.telegram_id) if (o.user and o.user.telegram_id) else "—",
    },
    "telegram_username": {
        "title": "یوزرنیم تلگرام",
        "align": "center",
        "getter": lambda o: f"@{o.user.username}" if (o.user and o.user.username) else "—",
    },
    "delivery_type": {
        "title": "شیوه تحویل",
        "align": "center",
        "getter": _get_order_delivery_name,
    },
    "shipping_cost": {
        "title": "هزینه ارسال (تومان)",
        "align": "center",
        "getter": lambda o: o.shipping_cost_irr or 0,
    },
    "tracking_info": {
        "title": "کد رهگیری / مشخصات ارسال",
        "align": "right",
        "getter": _get_order_tracking_info,
    },
    "shipping_address": {
        "title": "آدرس تحویل",
        "align": "right",
        "getter": lambda o: o.shipping_address or (o.user.address if o.user else "—"),
    },
    "postal_code": {
        "title": "کد پستی",
        "align": "center",
        "getter": lambda o: o.shipping_postal_code or (o.user.postal_code if o.user else "—"),
    },
    "total_amount_irr": {
        "title": "مبلغ نهایی فاکتور (تومان)",
        "align": "center",
        "getter": lambda o: o.total_amount_irr or 0,
    },
    "discount_amount": {
        "title": "مبلغ تخفیف (تومان)",
        "align": "center",
        "getter": lambda o: o.discount_amount_irr or 0,
    },
    "coupon_code": {
        "title": "کد تخفیف",
        "align": "center",
        "getter": lambda o: o.coupon_code or "—",
    },
    "wallet_paid": {
        "title": "پرداخت از کیف‌پول (تومان)",
        "align": "center",
        "getter": lambda o: o.wallet_paid_amount_irr or 0,
    },
    "currency": {
        "title": "واحد و مبلغ ارزی",
        "align": "center",
        "getter": lambda o: f"{o.total_amount_currency:.2f} {o.currency}" if o.total_amount_currency else (o.currency or "IRT"),
    },
    "payment_method": {
        "title": "شیوه پرداخت",
        "align": "center",
        "getter": lambda o: o.payment_gateway_type or "کارت به کارت",
    },
    "bank_card": {
        "title": "کارت / حساب مقصد",
        "align": "center",
        "getter": _get_order_bank_card,
    },
    "items_summary": {
        "title": "خلاصه اقلام و تعداد",
        "align": "right",
        "getter": _get_order_items_summary,
    },
    "items_count": {
        "title": "تعداد کل اقلام",
        "align": "center",
        "getter": _get_order_items_count,
    },
    "customer_notes": {
        "title": "توضیحات مشتری",
        "align": "right",
        "getter": lambda o: o.customer_notes or "—",
    },
    "admin_notes": {
        "title": "یادداشت مدیر / انبار",
        "align": "right",
        "getter": lambda o: o.admin_notes or (o.shipping_note or "—"),
    },
    "shipped_at": {
        "title": "تاریخ ارسال / تحویل",
        "align": "center",
        "getter": lambda o: o.shipped_at.strftime("%Y/%m/%d %H:%M") if o.shipped_at else "—",
    },
}


def export_orders_to_excel(
    orders: List[Order], selected_columns: Optional[List[str]] = None
) -> bytes:
    """
    Generate comprehensive Excel workbook for orders and invoice details
    with optional column selection.
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    # Determine active columns
    if selected_columns:
        valid_cols = [c for c in selected_columns if c in ORDER_EXPORT_COLUMNS]
        if not valid_cols:
            valid_cols = list(ORDER_EXPORT_COLUMNS.keys())
    else:
        valid_cols = list(ORDER_EXPORT_COLUMNS.keys())

    headers = [ORDER_EXPORT_COLUMNS[c]["title"] for c in valid_cols]
    _format_sheet(ws, "گزارش جامع سفارشات", headers)

    current_row = 2
    for o in orders:
        row_vals = []
        for c in valid_cols:
            getter = ORDER_EXPORT_COLUMNS[c]["getter"]
            try:
                row_vals.append(getter(o))
            except Exception:
                row_vals.append("—")

        _append_safe_row(ws, row_vals)

        # Height based on items summary if included
        items_lines = 1
        if "items_summary" in valid_cols:
            idx = valid_cols.index("items_summary")
            summary_val = str(row_vals[idx])
            items_lines = max(1, len(summary_val.split("\n")))
        ws.row_dimensions[current_row].height = max(24, items_lines * 16)

        for col_idx, col_key in enumerate(valid_cols, 1):
            cell = ws.cell(row=current_row, column=col_idx)
            cell.font = DATA_FONT
            cell.border = THIN_BORDER
            col_align = ORDER_EXPORT_COLUMNS[col_key].get("align", "center")
            cell.alignment = RIGHT_ALIGN if col_align == "right" else CENTER_ALIGN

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
