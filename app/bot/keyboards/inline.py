from typing import List
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from app.models.product import Category, Product

def get_categories_keyboard(categories: List[Category]) -> InlineKeyboardMarkup:
    """List of shop categories"""
    buttons = []
    for cat in categories:
        buttons.append([InlineKeyboardButton(text=f"📂 {cat.name}", callback_data=f"cat:{cat.id}:1")])
    
    buttons.append([InlineKeyboardButton(text="🔍 مشاهده همه محصولات", callback_data="all_prods:1")])
    buttons.append([InlineKeyboardButton(text="🛒 مشاهده سبد خرید", callback_data="view_cart")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_products_keyboard(
    products: List[Product],
    cat_id: int = 0,
    page: int = 1,
    has_next: bool = False
) -> InlineKeyboardMarkup:
    """Pagination list of products"""
    buttons = []
    for prod in products:
        stock_badge = "✅" if prod.stock_quantity > 0 else "❌ ناموجود"
        price_text = f"{prod.current_price_irr:,.0f} ت" if prod.current_price_irr > 0 else "استعلام"
        title = f"{prod.title} | {price_text} ({stock_badge})"
        buttons.append([InlineKeyboardButton(text=title, callback_data=f"prod:{prod.id}")])

    # Navigation pagination row
    nav_row = []
    if page > 1:
        prev_data = f"cat:{cat_id}:{page-1}" if cat_id > 0 else f"all_prods:{page-1}"
        nav_row.append(InlineKeyboardButton(text="⬅️ قبلی", callback_data=prev_data))
    
    nav_row.append(InlineKeyboardButton(text=f"صفحه {page}", callback_data="noop"))

    if has_next:
        next_data = f"cat:{cat_id}:{page+1}" if cat_id > 0 else f"all_prods:{page+1}"
        nav_row.append(InlineKeyboardButton(text="بعدی ➡️", callback_data=next_data))

    if nav_row:
        buttons.append(nav_row)

    buttons.append([
        InlineKeyboardButton(text="📂 دسته‌بندی‌ها", callback_data="view_categories"),
        InlineKeyboardButton(text="🛒 سبد خرید", callback_data="view_cart")
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_product_detail_keyboard(product: Product, in_cart_qty: int = 0) -> InlineKeyboardMarkup:
    """Keyboard on single product view with Add/Remove from cart buttons"""
    buttons = []

    if product.stock_quantity > 0:
        if in_cart_qty == 0:
            buttons.append([
                InlineKeyboardButton(text="➕ افزودن به سبد خرید", callback_data=f"cart_add:{product.id}")
            ])
        else:
            buttons.append([
                InlineKeyboardButton(text="➖", callback_data=f"cart_sub:{product.id}"),
                InlineKeyboardButton(text=f"🛒 {in_cart_qty} عدد در سبد", callback_data="view_cart"),
                InlineKeyboardButton(text="➕", callback_data=f"cart_add:{product.id}")
            ])
    else:
        buttons.append([
            InlineKeyboardButton(text="❌ کالا ناموجود است", callback_data="noop")
        ])

    buttons.append([
        InlineKeyboardButton(text="🛒 تکمیل خرید و پرداخت", callback_data="view_cart"),
        InlineKeyboardButton(text="🔙 بازگشت به لیست", callback_data="view_categories")
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_cart_keyboard(cart_items: list) -> InlineKeyboardMarkup:
    """Interactive cart controls"""
    buttons = []
    for item in cart_items:
        p_id = item["product_id"]
        title = item["title"]
        qty = item["quantity"]
        buttons.append([
            InlineKeyboardButton(text=f"❌ حذف {title[:15]}", callback_data=f"cart_del:{p_id}"),
            InlineKeyboardButton(text="➖", callback_data=f"cart_sub:{p_id}"),
            InlineKeyboardButton(text=f"{qty} عدد", callback_data="noop"),
            InlineKeyboardButton(text="➕", callback_data=f"cart_add:{p_id}"),
        ])

    if cart_items:
        buttons.append([
            InlineKeyboardButton(text="💳 ثبت سفارش و پرداخت نهایی", callback_data="start_checkout")
        ])
        buttons.append([
            InlineKeyboardButton(text="🗑 خالی کردن کل سبد خرید", callback_data="cart_clear")
        ])

    buttons.append([
        InlineKeyboardButton(text="🛍 ادامه خرید و افزودن کالا", callback_data="view_categories")
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_admin_main_keyboard() -> InlineKeyboardMarkup:
    """Admin dashboard keyboard inside Telegram"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📊 آمار فروش و سفارشات", callback_data="admin_stats"),
            InlineKeyboardButton(text="🧾 فیش‌های در انتظار تایید", callback_data="admin_pending_receipts")
        ],
        [
            InlineKeyboardButton(text="⚠️ بررسی کسری انبار", callback_data="admin_stock_alerts"),
            InlineKeyboardButton(text="💵 به‌روزرسانی نرخ دلار", callback_data="admin_update_dollar")
        ],
        [
            InlineKeyboardButton(text="💳 کارت‌های بانکی فعال", callback_data="admin_cards_info"),
            InlineKeyboardButton(text="🔄 گزارش دستی به سوپرگروه", callback_data="admin_send_report")
        ]
    ])
