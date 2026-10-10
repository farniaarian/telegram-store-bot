from typing import List
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from app.config import settings
from app.models.product import Category, Product

def get_categories_keyboard(categories: List[Category]) -> InlineKeyboardMarkup:
    """List of shop categories and filter buttons"""
    buttons = []

    # 2 columns of categories
    row = []
    for cat in categories:
        row.append(InlineKeyboardButton(text=f"📂 {cat.name}", callback_data=f"cat:{cat.id}:1"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    # Brand and Tag filter buttons
    buttons.append([
        InlineKeyboardButton(text="🏷 Filter by Brand", callback_data="view_brands"),
        InlineKeyboardButton(text="#️⃣ Filter by Tag", callback_data="view_tags")
    ])
    buttons.append([
        InlineKeyboardButton(text="📦 View All Products", callback_data="all_prods:1")
    ])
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

    buttons.append([InlineKeyboardButton(text="🔙 Back to Categories", callback_data="view_categories")])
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

    buttons.append([InlineKeyboardButton(text="🔙 Back to Categories", callback_data="view_categories")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_products_keyboard(
    products: List[Product],
    filter_type: str = "all",
    filter_val: str = "0",
    page: int = 1,
    has_next: bool = False,
    currency: str = "USD",
    usd_rate: float = 1.0,
    eur_rate: float = 0.92
) -> InlineKeyboardMarkup:
    """Pagination list of products for any filter with multi-currency price badges"""
    buttons = []
    curr = (currency or "USD").upper()
    for prod in products:
        stock_badge = "✅" if (prod.stock_quantity or 0) > 0 else "❌ Out of Stock"
        if getattr(prod, "is_catalog", False):
            price_text = "📞 Price Inquiry"
        elif curr == "EUR":
            price_text = prod.formatted_price_eur
        else:
            price_text = prod.formatted_price_usd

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

    nav_row = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ Prev", callback_data=make_cb(page - 1)))
    nav_row.append(InlineKeyboardButton(text=f"Page {page}", callback_data="noop"))
    if has_next:
        nav_row.append(InlineKeyboardButton(text="Next ➡️", callback_data=make_cb(page + 1)))

    if len(nav_row) > 1:
        buttons.append(nav_row)

    buttons.append([InlineKeyboardButton(text="🔙 Back to Categories", callback_data="view_categories")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_product_detail_keyboard(product: Product, in_cart_qty: int = 0, is_wishlisted: bool = False) -> InlineKeyboardMarkup:
    """Buttons displayed under product detail message with Add/Remove, Wishlist toggle, and navigation"""
    buttons = []

    wish_text = "💔 Remove from Wishlist" if is_wishlisted else "❤️ Add to Wishlist"
    wish_btn = InlineKeyboardButton(text=wish_text, callback_data=f"wish_toggle:{product.id}")

    if getattr(product, "is_sale_upcoming", False):
        buttons.append(
            [
                InlineKeyboardButton(
                    text="⏳ قفل تا شروع فروش (به زودی)",
                    callback_data=f"sale_locked:{product.id}",
                )
            ]
        )
        buttons.append([wish_btn])
        buttons.append(
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به لیست", callback_data="view_categories"
                )
            ]
        )
        return InlineKeyboardMarkup(inline_keyboard=buttons)

    if getattr(product, "is_catalog", False):
        if product.is_variable:
            buttons.append([
                InlineKeyboardButton(text="⚙️ Select Option & Inquire", callback_data=f"prod_vars:{product.id}")
            ])
        else:
            buttons.append([
                InlineKeyboardButton(text="📩 Submit Price Inquiry", callback_data=f"inquire_prod:{product.id}")
            ])
        buttons.append([wish_btn])
        buttons.append([
            InlineKeyboardButton(text="🔙 Back to Catalog", callback_data="view_categories")
        ])
        return InlineKeyboardMarkup(inline_keyboard=buttons)

    if product.is_variable:
        if product.is_in_stock:
            buttons.append([
                InlineKeyboardButton(text="⚙️ Select Option / Variation", callback_data=f"prod_vars:{product.id}")
            ])
        else:
            buttons.append([
                InlineKeyboardButton(text="❌ Out of Stock", callback_data="noop")
            ])
    elif (product.stock_quantity or 0) > 0:
        if in_cart_qty == 0:
            buttons.append([
                InlineKeyboardButton(text="➕ Add to Cart", callback_data=f"cart_add:{product.id}")
            ])
        else:
            buttons.append([
                InlineKeyboardButton(text="➖", callback_data=f"cart_sub:{product.id}"),
                InlineKeyboardButton(text=f"🛒 {in_cart_qty} in cart", callback_data="view_cart"),
                InlineKeyboardButton(text="➕", callback_data=f"cart_add:{product.id}")
            ])
    else:
        buttons.append([
            InlineKeyboardButton(text="❌ Out of Stock", callback_data="noop")
        ])

    buttons.append([wish_btn])
    buttons.append([
        InlineKeyboardButton(text="🛒 View Cart & Checkout", callback_data="view_cart"),
        InlineKeyboardButton(text="🔙 Back to Catalog", callback_data="view_categories")
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_cart_keyboard(cart_items: list) -> InlineKeyboardMarkup:
    """Interactive cart controls"""
    buttons = []
    for item in cart_items:
        cart_key = item.get("cart_key", str(item["product_id"]))
        title = item["title"]
        qty = item["quantity"]
        buttons.append([
            InlineKeyboardButton(text=f"❌ Remove {title[:12]}", callback_data=f"cart_del:{cart_key}"),
            InlineKeyboardButton(text="➖", callback_data=f"cart_sub:{cart_key}"),
            InlineKeyboardButton(text=f"{qty}x", callback_data="noop"),
            InlineKeyboardButton(text="➕", callback_data=f"cart_add:{cart_key}"),
        ])

    if cart_items:
        buttons.append([
            InlineKeyboardButton(text="💳 Proceed to Checkout", callback_data="start_checkout")
        ])
        buttons.append([
            InlineKeyboardButton(text="🗑 Clear Entire Cart", callback_data="cart_clear")
        ])

    buttons.append([
        InlineKeyboardButton(text="🛍 Continue Shopping", callback_data="view_categories")
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_admin_main_keyboard() -> InlineKeyboardMarkup:
    """Admin dashboard keyboard inside Telegram"""
    admin_login_url = settings.clean_webapp_url.replace('/webapp', '/admin/login')
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="📊 Sales Stats", callback_data="admin_stats"),
            InlineKeyboardButton(text="🧾 Pending Orders", callback_data="admin_pending_receipts")
        ],
        [
            InlineKeyboardButton(text="💾 Database Backup", callback_data="admin_get_backup"),
            InlineKeyboardButton(text="💵 Exchange Rates", callback_data="admin_update_dollar")
        ],
        [
            InlineKeyboardButton(text="⚠️ Stock Alerts", callback_data="admin_stock_alerts"),
            InlineKeyboardButton(text="💳 Payment Accounts", callback_data="admin_cards_info")
        ],
        [
            InlineKeyboardButton(text="🛍 Customer View", callback_data="admin_view_as_customer"),
            InlineKeyboardButton(text="🌐 Open Web Admin", url=admin_login_url)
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

def get_currency_keyboard(current_currency: str = "USD") -> InlineKeyboardMarkup:
    """Keyboard to pick preferred currency: USD or EUR"""
    curr = (current_currency or "USD").upper()
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if curr == 'USD' else ''}🇺🇸 US Dollar (USD $)",
                callback_data="set_curr:USD"
            )
        ],
        [
            InlineKeyboardButton(
                text=f"{'✅ ' if curr == 'EUR' else ''}🇪🇺 Euro (EUR €)",
                callback_data="set_curr:EUR"
            )
        ]
    ])

def get_international_gateways_keyboard() -> InlineKeyboardMarkup:
    """Keyboard for choosing international payment gateway"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="💳 Credit / Debit Card (Stripe)",
                callback_data="gw_choice:STRIPE"
            )
        ],
        [
            InlineKeyboardButton(
                text="🅿️ PayPal Express",
                callback_data="gw_choice:PAYPAL"
            )
        ],
        [
            InlineKeyboardButton(
                text="🪙 Crypto (USDT TRC20 / ERC20)",
                callback_data="gw_choice:CRYPTO"
            )
        ],
        [
            InlineKeyboardButton(
                text="🏦 SEPA / Bank Wire Transfer",
                callback_data="gw_choice:WIRE_TRANSFER"
            )
        ]
    ])
