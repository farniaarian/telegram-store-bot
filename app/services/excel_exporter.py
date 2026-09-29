import io
from typing import List, Dict, Any, Optional
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

try:
    from openpyxl.drawing.image import Image as OpenpyxlImage
except ImportError:
    OpenpyxlImage = None

from app.models.product import Product
from app.models.order import Order, OrderStatus
from app.models.card import BankCard
import os
import logging
from pathlib import Path

try:
    from PIL import Image as PILImage
except ImportError:
    PILImage = None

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
HEADER_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
DATA_FONT = Font(name="Calibri", size=9)
BOLD_DATA_FONT = Font(name="Calibri", size=9, bold=True)
SUB_ROW_FILL = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")

THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)

CENTER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
RIGHT_ALIGN = Alignment(horizontal="right", vertical="center", wrap_text=True)
LEFT_ALIGN = Alignment(horizontal="left", vertical="center", wrap_text=True)


def _format_sheet(ws, title: str, headers: List[str]):
    """Apply LTR view, English titles, styled headers and borders"""
    ws.title = title
    ws.views.sheetView[0].rightToLeft = False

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
        "title": "Product ID (SKU)",
        "align": "center",
        "getter": lambda p: p.id,
        "var_getter": lambda v, p: f"V-{v.id}",
    },
    "image_preview": {
        "title": "Thumbnail",
        "align": "center",
        "getter": lambda p: "",
        "var_getter": lambda v, p: "",
    },
    "title": {
        "title": "Product Title",
        "align": "left",
        "getter": lambda p: p.title,
        "var_getter": lambda v, p: f"↳ Option: {v.title}",
    },
    "type": {
        "title": "Product Type",
        "align": "center",
        "getter": lambda p: "Variable" if p.is_variable else "Simple",
        "var_getter": lambda v, p: "Variation",
    },
    "parent_id": {
        "title": "Parent ID",
        "align": "center",
        "getter": lambda p: "—",
        "var_getter": lambda v, p: p.id,
    },
    "category": {
        "title": "Category",
        "align": "left",
        "getter": lambda p: p.category.name if p.category else "General",
        "var_getter": lambda v, p: p.category.name if p.category else "General",
    },
    "brand": {
        "title": "Brand",
        "align": "left",
        "getter": lambda p: p.brand or "—",
        "var_getter": lambda v, p: p.brand or "—",
    },
    "tags": {
        "title": "Tags",
        "align": "left",
        "getter": lambda p: p.tags or "—",
        "var_getter": lambda v, p: "—",
    },
    "base_price_usd": {
        "title": "Base Price ($)",
        "align": "center",
        "getter": lambda p: f"${p.base_price_usd:.2f}" if p.base_price_usd else "—",
        "var_getter": lambda v, p: f"${v.base_price_usd:.2f}" if v.base_price_usd else "—",
    },
    "current_price_usd": {
        "title": "Retail Price ($)",
        "align": "center",
        "getter": lambda p: f"${p.current_price_usd:.2f}" if getattr(p, "current_price_usd", None) else (f"${p.base_price_usd:.2f}" if p.base_price_usd else "—"),
        "var_getter": lambda v, p: f"${v.base_price_usd:.2f}" if v.base_price_usd else "—",
    },
    "custom_margin": {
        "title": "Margin (%)",
        "align": "center",
        "getter": lambda p: (
            f"{p.custom_margin_percent}%" if p.custom_margin_percent is not None else "Global"
        ),
        "var_getter": lambda v, p: (
            f"{v.custom_margin_percent}%" if v.custom_margin_percent is not None else "Inherit"
        ),
    },
    "custom_fee": {
        "title": "Fixed Fee ($)",
        "align": "center",
        "getter": lambda p: f"${p.custom_fixed_fee:.2f}" if p.custom_fixed_fee else "Global",
        "var_getter": lambda v, p: f"${v.custom_fixed_fee:.2f}" if v.custom_fixed_fee else "Inherit",
    },
    "wholesale_price_usd": {
        "title": "Wholesale Price ($)",
        "align": "center",
        "getter": lambda p: f"${p.wholesale_price_usd:.2f}" if p.wholesale_price_usd else "—",
        "var_getter": lambda v, p: f"${v.wholesale_price_usd:.2f}" if v.wholesale_price_usd else "—",
    },
    "min_wholesale_quantity": {
        "title": "Min Wholesale Qty",
        "align": "center",
        "getter": lambda p: p.min_wholesale_quantity or 1,
        "var_getter": lambda v, p: v.min_wholesale_quantity or 1,
    },
    "stock_quantity": {
        "title": "Stock Quantity",
        "align": "center",
        "getter": lambda p: p.total_stock if p.is_variable else (p.stock_quantity or 0),
        "var_getter": lambda v, p: v.stock_quantity or 0,
    },
    "low_stock_threshold": {
        "title": "Low Stock Threshold",
        "align": "center",
        "getter": lambda p: p.low_stock_threshold or 3,
        "var_getter": lambda v, p: p.low_stock_threshold or 3,
    },
    "is_active": {
        "title": "Status",
        "align": "center",
        "getter": lambda p: "Active" if p.is_active else "Inactive",
        "var_getter": lambda v, p: "Active" if v.is_active else "Inactive",
    },
    "channel_status": {
        "title": "Telegram Channel",
        "align": "center",
        "getter": lambda p: (
            f"Posted ({p.channel_posted_at.strftime('%Y-%m-%d')})"
            if p.is_channel_posted and p.channel_posted_at
            else ("Posted" if p.is_channel_posted else "Not Posted")
        ),
        "var_getter": lambda v, p: (
            f"Posted ({p.channel_posted_at.strftime('%Y-%m-%d')})"
            if p.is_channel_posted and p.channel_posted_at
            else ("Posted" if p.is_channel_posted else "Not Posted")
        ),
    },
    "wc_product_id": {
        "title": "WooCommerce ID",
        "align": "center",
        "getter": lambda p: p.wc_product_id or "—",
        "var_getter": lambda v, p: v.wc_variation_id or "—",
    },
    "sku": {
        "title": "SKU Code",
        "align": "center",
        "getter": lambda p: getattr(p, "sku", None) or "—",
        "var_getter": lambda v, p: getattr(v, "sku", None) or "—",
    },
    "image_url": {
        "title": "Image URL",
        "align": "left",
        "getter": lambda p: p.image_url or "—",
        "var_getter": lambda v, p: v.image_url if getattr(v, "image_url", None) else (p.image_url or "—"),
    },
    "description": {
        "title": "Description",
        "align": "left",
        "getter": lambda p: p.description or "",
        "var_getter": lambda v, p: "",
    },
    "created_at": {
        "title": "Created Date",
        "align": "center",
        "getter": lambda p: p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "",
        "var_getter": lambda v, p: p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "",
    },
}


def export_products_to_excel(
    products: List[Product], selected_columns: Optional[List[str]] = None
) -> bytes:
    """
    Generate comprehensive Excel workbook for all products and their variations
    supporting dynamic column selection.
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
    _format_sheet(ws, "Product Catalog & Inventory", headers)

    has_img_preview = "image_preview" in valid_keys and OpenpyxlImage is not None
    img_col_letter = None
    if has_img_preview:
        img_col_idx = valid_keys.index("image_preview") + 1
        img_col_letter = get_column_letter(img_col_idx)

    img_buffers: List[io.BytesIO] = []

    current_row = 2
    for p in products:
        row_data = [PRODUCT_EXPORT_COLUMNS[k]["getter"](p) for k in valid_keys]
        _append_safe_row(ws, row_data)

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

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()


# Helper Getters for Order Export
def _get_order_status_title(order: Order) -> str:
    status_map = {
        OrderStatus.PENDING_PAYMENT.value: "Pending Payment",
        OrderStatus.PENDING_APPROVAL.value: "Pending Verification",
        OrderStatus.APPROVED.value: "Processing",
        OrderStatus.SHIPPED.value: "Shipped",
        OrderStatus.DELIVERED.value: "Delivered",
        OrderStatus.CANCELLED.value: "Cancelled",
        OrderStatus.REJECTED.value: "Rejected",
        OrderStatus.REFUNDED.value: "Refunded",
        OrderStatus.INQUIRY.value: "Price Inquiry",
    }
    return status_map.get(order.status, order.status or "—")


def _get_order_delivery_name(order: Order) -> str:
    delivery_map = {
        "EXPRESS": "Express Courier",
        "COURIER": "Local Courier",
        "DHL": "DHL Express",
        "FEDEX": "FedEx Priority",
        "POST": "Standard Postal Shipping",
        "IN_PERSON": "In-Store Pickup",
        "PICKUP": "In-Store Pickup",
        "CUSTOM": "Custom Shipping",
    }
    raw = getattr(order, "resolved_delivery_type", order.delivery_type)
    return delivery_map.get(raw, raw or "Standard Shipping")


def _get_order_tracking_info(order: Order) -> str:
    parts = []
    if order.tracking_code:
        parts.append(f"Tracking: {order.tracking_code}")
    if order.courier_name:
        parts.append(f"Carrier: {order.courier_name}")
    if order.courier_phone:
        parts.append(f"Contact: {order.courier_phone}")
    if order.pickup_address:
        parts.append(f"Pickup Location: {order.pickup_address}")
    return " | ".join(parts) if parts else "—"


def _get_order_items_summary(order: Order) -> str:
    if not order.items:
        return "—"
    items_summary = []
    for item in order.items:
        v_title = f" ({item.variation_title})" if item.variation_title else ""
        price_val = f"${item.unit_price_usd:.2f}" if getattr(item, "unit_price_usd", None) else f"${(item.unit_price_irr or 0) / 100.0:.2f}"
        items_summary.append(
            f"{item.quantity} × {item.product_title}{v_title} ({price_val})"
        )
    return "\n".join(items_summary) if items_summary else "—"


def _get_order_items_count(order: Order) -> int:
    if not order.items:
        return 0
    return sum(it.quantity for it in order.items)


def _get_order_payment_account(order: Order) -> str:
    if order.bank_card:
        card = order.bank_card
        net = card.bank_name or card.gateway_type or ""
        holder = f" ({card.cardholder_name})" if card.cardholder_name else ""
        return f"{net} - {card.card_number}{holder}"
    if order.payment_account_identifier:
        return order.payment_account_identifier
    return "—"


ORDER_EXPORT_COLUMNS: Dict[str, Dict[str, Any]] = {
    "order_number": {
        "title": "Order Number",
        "align": "center",
        "getter": lambda o: o.order_number,
    },
    "created_at": {
        "title": "Order Date",
        "align": "center",
        "getter": lambda o: o.created_at.strftime("%Y-%m-%d %H:%M") if o.created_at else "—",
    },
    "status": {
        "title": "Order Status",
        "align": "center",
        "getter": _get_order_status_title,
    },
    "order_type": {
        "title": "Order Type",
        "align": "center",
        "getter": lambda o: "Wholesale" if o.is_wholesale else "Retail",
    },
    "customer_name": {
        "title": "Recipient Name",
        "align": "left",
        "getter": lambda o: o.shipping_full_name or (o.user.full_name if o.user else "—"),
    },
    "customer_phone": {
        "title": "Phone Number",
        "align": "center",
        "getter": lambda o: o.shipping_phone or (o.user.phone_number if o.user else "—"),
    },
    "telegram_id": {
        "title": "Telegram ID",
        "align": "center",
        "getter": lambda o: str(o.user.telegram_id) if (o.user and o.user.telegram_id) else "—",
    },
    "telegram_username": {
        "title": "Telegram Username",
        "align": "center",
        "getter": lambda o: f"@{o.user.username}" if (o.user and o.user.username) else "—",
    },
    "delivery_type": {
        "title": "Delivery Method",
        "align": "center",
        "getter": _get_order_delivery_name,
    },
    "shipping_cost": {
        "title": "Shipping Cost ($)",
        "align": "center",
        "getter": lambda o: f"${getattr(o, 'shipping_cost_usd', (o.shipping_cost_irr or 0) / 100.0):.2f}",
    },
    "tracking_info": {
        "title": "Tracking & Courier Info",
        "align": "left",
        "getter": _get_order_tracking_info,
    },
    "shipping_address": {
        "title": "Delivery Address",
        "align": "left",
        "getter": lambda o: o.shipping_address or (o.user.address if o.user else "—"),
    },
    "postal_code": {
        "title": "Postal / ZIP Code",
        "align": "center",
        "getter": lambda o: o.shipping_postal_code or (o.user.postal_code if o.user else "—"),
    },
    "total_amount_usd": {
        "title": "Total Amount ($)",
        "align": "center",
        "getter": lambda o: f"${(o.total_amount_currency or (o.total_amount_irr or 0) / 100.0):.2f}",
    },
    "discount_amount": {
        "title": "Discount ($)",
        "align": "center",
        "getter": lambda o: f"${(o.discount_amount_currency or (o.discount_amount_irr or 0) / 100.0):.2f}",
    },
    "coupon_code": {
        "title": "Coupon Code",
        "align": "center",
        "getter": lambda o: o.coupon_code or "—",
    },
    "wallet_paid": {
        "title": "Wallet Paid ($)",
        "align": "center",
        "getter": lambda o: f"${(o.wallet_paid_amount_currency or (o.wallet_paid_amount_irr or 0) / 100.0):.2f}",
    },
    "currency": {
        "title": "Currency & Amount",
        "align": "center",
        "getter": lambda o: f"{o.total_amount_currency:.2f} {o.currency}" if o.total_amount_currency else f"{(o.total_amount_irr or 0) / 100.0:.2f} {o.currency or 'USD'}",
    },
    "payment_method": {
        "title": "Payment Method",
        "align": "center",
        "getter": lambda o: o.payment_gateway_type or "Wire / Card",
    },
    "bank_card": {
        "title": "Payment Account",
        "align": "left",
        "getter": _get_order_payment_account,
    },
    "items_summary": {
        "title": "Items Summary",
        "align": "left",
        "getter": _get_order_items_summary,
    },
    "items_count": {
        "title": "Total Items",
        "align": "center",
        "getter": _get_order_items_count,
    },
    "customer_notes": {
        "title": "Customer Notes",
        "align": "left",
        "getter": lambda o: o.customer_notes or "—",
    },
    "admin_notes": {
        "title": "Admin Notes",
        "align": "left",
        "getter": lambda o: o.admin_notes or (o.shipping_note or "—"),
    },
    "shipped_at": {
        "title": "Shipped Date",
        "align": "center",
        "getter": lambda o: o.shipped_at.strftime("%Y-%m-%d %H:%M") if o.shipped_at else "—",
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
    _format_sheet(ws, "Orders Report", headers)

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
            cell.alignment = (
                LEFT_ALIGN
                if col_align == "left"
                else (RIGHT_ALIGN if col_align == "right" else CENTER_ALIGN)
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
        "User ID",
        "Telegram ID",
        "Full Name",
        "Username",
        "Phone Number",
        "Customer Tier",
        "Wallet Balance ($)",
        "Loyalty Points",
        "Preferred Currency",
        "Total Orders",
        "Total Spent ($)",
        "Address",
        "Postal / ZIP Code",
        "Referral Code",
        "Referrer ID",
        "Account Status",
        "Registered Date",
    ]

    _format_sheet(ws, "Customers & Members", headers)

    current_row = 2
    for item in users_data:
        u = item["user"]
        role_label = (
            "Marketing Partner"
            if getattr(u, "is_visitor", False)
            else ("Wholesale Client" if u.is_wholesale else "Retail Customer")
        )
        status_label = "Blocked" if u.is_blocked else "Active"
        tg_user = f"@{u.username}" if u.username else "—"
        created_str = u.created_at.strftime("%Y-%m-%d %H:%M") if u.created_at else ""

        wallet_usd = f"${(u.wallet_balance_irr or 0) / 100.0:.2f}"
        total_spend_usd = f"${item.get('total_spend_irr', 0) / 100.0:.2f}"

        _append_safe_row(
            ws,
            [
                u.id,
                u.telegram_id,
                u.full_name or "—",
                tg_user,
                u.phone_number or "—",
                role_label,
                wallet_usd,
                u.loyalty_points or 0,
                u.preferred_currency or "USD",
                item.get("orders_count", 0),
                total_spend_usd,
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
            cell.alignment = LEFT_ALIGN if col_idx in [3, 12] else CENTER_ALIGN

        current_row += 1

    _auto_fit_columns(ws, max_limit=45)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()


def export_cards_to_excel(cards: List[BankCard]) -> bytes:
    """
    Generate Excel workbook for configured payment accounts and crypto wallets.
    """
    wb = openpyxl.Workbook()
    ws = wb.active

    headers = [
        "ID",
        "Payment Gateway / Method",
        "Currency",
        "Account / Wallet Address",
        "Bank / Network Name",
        "Account Holder Name",
        "IBAN / Memo Tag",
        "Total Transactions",
        "Assigned Telegram Admin",
        "Status",
        "Instructions",
        "Last Used Date",
    ]

    _format_sheet(ws, "Payment Accounts", headers)

    current_row = 2
    for c in cards:
        active_label = "Active in Rotation" if c.is_active else "Inactive"
        last_used = c.last_used_at.strftime("%Y-%m-%d %H:%M") if c.last_used_at else "—"

        _append_safe_row(
            ws,
            [
                c.id,
                c.gateway_type or "CRYPTO_WALLET",
                c.currency or "USD",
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
            cell.alignment = LEFT_ALIGN if col_idx in [4, 6, 11] else CENTER_ALIGN

        current_row += 1

    _auto_fit_columns(ws)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.getvalue()
