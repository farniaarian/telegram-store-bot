from typing import List
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from app.config import settings
from app.models.product import Category, Product

def get_categories_keyboard(categories: List[Category]) -> InlineKeyboardMarkup:
    """List of shop categories and filter buttons"""
    buttons = [
        [
            InlineKeyboardButton(
                text="📱 باز کردن فروشگاه هوشمند (Mini App)",
                web_app=WebAppInfo(url=f"{settings.WEBAPP_URL}/webapp")
            )
        ]
    ]
    for cat in categories:
        buttons.append([InlineKeyboardButton(text=f"📂 {cat.name}", callback_data=f"cat:{cat.id}:1")])
    
    # Brand and Tag filter buttons
    buttons.append([
        InlineKeyboardButton(text="🏷 فیلتر بر اساس برند", callback_data="view_brands"),
        InlineKeyboardButton(text="#️⃣ فیلتر بر اساس برچسب", callback_data="view_tags")
    ])

    buttons.append([
        InlineKeyboardButton(text="🔍 جستجوی کالا", callback_data="start_search"),
        InlineKeyboardButton(text="📦 همه محصولات", callback_data="all_prods:1")
    ])
    buttons.append([InlineKeyboardButton(text="🛒 مشاهده سبد خرید", callback_data="view_cart")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_brands_keyboard(brands: List[str]) -> InlineKeyboardMarkup:
    """List of available brands"""
    buttons = []
    row = []
    for b in brands:
        if not b:
            continue
        row.append(InlineKeyboardButton(text=f"🏷 {b}", callback_data=f"brand:{b}:1"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    buttons.append([InlineKeyboardButton(text="🔙 بازگشت به دسته‌بندی‌ها", callback_data="view_categories")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_tags_keyboard(tags: List[str]) -> InlineKeyboardMarkup:
    """List of available product tags"""
    buttons = []
    row = []
    for t in tags:
        if not t:
            continue
        row.append(InlineKeyboardButton(text=f"#{t}", callback_data=f"tag:{t}:1"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    buttons.append([InlineKeyboardButton(text="🔙 بازگشت به دسته‌بندی‌ها", callback_data="view_categories")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_products_keyboard(
    products: List[Product],
    filter_type: str = "all",
    filter_val: str = "0",
    page: int = 1,
    has_next: bool = False
) -> InlineKeyboardMarkup:
    """Pagination list of products for any filter (category, brand, tag, or all)"""
    buttons = []
    for prod in products:
        stock_badge = "✅" if prod.stock_quantity > 0 else "❌ ناموجود"
        price_text = f"{prod.current_price_irr:,.0f} ت" if prod.current_price_irr > 0 else "استعلام"
        brand_prefix = f"[{prod.brand}] " if prod.brand else ""
        title = f"{brand_prefix}{prod.title} | {price_text} ({stock_badge})"
        buttons.append([InlineKeyboardButton(text=title, callback_data=f"prod:{prod.id}")])

    # Helper to construct pagination callback
    def make_cb(target_page: int) -> str:
        if filter_type == "cat":
            return f"cat:{filter_val}:{target_page}"
        elif filter_type == "brand":
            return f"brand:{filter_val}:{target_page}"
        elif filter_type == "tag":
            return f"tag:{filter_val}:{target_page}"
        elif filter_type == "search":
            return f"search:{filter_val}:{target_page}"
        return f"all_prods:{target_page}"

    # Navigation pagination row
    nav_row = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ قبلی", callback_data=make_cb(page - 1)))
    
    nav_row.append(InlineKeyboardButton(text=f"صفحه {page}", callback_data="noop"))

    if has_next:
        nav_row.append(InlineKeyboardButton(text="بعدی ➡️", callback_data=make_cb(page + 1)))

    if nav_row:
        buttons.append(nav_row)

    buttons.append([
        InlineKeyboardButton(text="📂 دسته‌بندی‌ها و فیلترها", callback_data="view_categories"),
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

def get_shipping_methods_keyboard(methods) -> InlineKeyboardMarkup:
    """Keyboard for selecting a shipping method during checkout"""
    buttons = []
    for sm in methods:
        cost_text = sm.formatted_cost
        buttons.append([
            InlineKeyboardButton(
                text=f"🚚 {sm.title} ({cost_text})",
                callback_data=f"ship_method:{sm.id}"
            )
        ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)
