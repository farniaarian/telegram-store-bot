from typing import List
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from app.config import settings
from app.models.product import Category, Product


def get_categories_keyboard(categories: List[Category]) -> InlineKeyboardMarkup:
    """List of shop categories and filter buttons without duplicating reply keyboard buttons"""
    buttons = []

    # 2 columns of categories
    row = []
    for cat in categories:
        row.append(
            InlineKeyboardButton(text=f"📂 {cat.name}", callback_data=f"cat:{cat.id}:1")
        )
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    # Brand and Tag filter buttons
    buttons.append(
        [
            InlineKeyboardButton(text="🏷 فیلتر برندها", callback_data="view_brands"),
            InlineKeyboardButton(text="#️⃣ فیلتر برچسب‌ها", callback_data="view_tags"),
        ]
    )
    buttons.append(
        [
            InlineKeyboardButton(
                text="📦 مشاهده همه محصولات", callback_data="all_prods:1"
            )
        ]
    )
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

    buttons.append(
        [
            InlineKeyboardButton(
                text="🔙 بازگشت به دسته‌بندی‌ها", callback_data="view_categories"
            )
        ]
    )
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

    buttons.append(
        [
            InlineKeyboardButton(
                text="🔙 بازگشت به دسته‌بندی‌ها", callback_data="view_categories"
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_products_keyboard(
    products: List[Product],
    filter_type: str = "all",
    filter_val: str = "0",
    page: int = 1,
    has_next: bool = False,
    currency: str = "IRT",
    usd_rate: float = 93000.0,
    eur_rate: float = 100000.0,
) -> InlineKeyboardMarkup:
    """Pagination list of products for any filter with multi-currency price badges"""
    buttons = []
    curr = (currency or "IRT").upper()
    for prod in products:
        stock_badge = "✅" if prod.stock_quantity > 0 else "❌ ناموجود"
        if getattr(prod, "is_catalog", False):
            price_text = "📞 استعلام قیمت"
        elif curr == "USD":
            p_val = prod.current_price_irr / (usd_rate or 1.0)
            price_text = f"${p_val:,.1f}"
        elif curr == "EUR":
            p_val = prod.current_price_irr / (eur_rate or 1.0)
            price_text = f"€{p_val:,.1f}"
        else:
            price_text = (
                f"{prod.current_price_irr:,.0f} ت"
                if prod.current_price_irr > 0
                else "استعلام"
            )

        brand_prefix = f"[{prod.brand}] " if prod.brand else ""
        title = f"{brand_prefix}{prod.title} | {price_text} ({stock_badge})"
        buttons.append(
            [InlineKeyboardButton(text=title, callback_data=f"prod:{prod.id}")]
        )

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
        nav_row.append(
            InlineKeyboardButton(text="⬅️ قبلی", callback_data=make_cb(page - 1))
        )

    nav_row.append(InlineKeyboardButton(text=f"صفحه {page}", callback_data="noop"))

    if has_next:
        nav_row.append(
            InlineKeyboardButton(text="بعدی ➡️", callback_data=make_cb(page + 1))
        )

    if nav_row:
        buttons.append(nav_row)

    buttons.append(
        [
            InlineKeyboardButton(
                text="📂 دسته‌بندی‌ها و فیلترها", callback_data="view_categories"
            ),
            InlineKeyboardButton(text="🛒 سبد خرید", callback_data="view_cart"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_product_detail_keyboard(
    product: Product, in_cart_qty: int = 0, is_wishlisted: bool = False
) -> InlineKeyboardMarkup:
    """Keyboard on single product view with Add/Remove, Wishlist toggle, or Variation Selection buttons"""
    buttons = []

    wish_text = "💔 حذف از علاقه‌مندی‌ها" if is_wishlisted else "❤️ افزودن به علاقه‌مندی‌ها"
    wish_btn = InlineKeyboardButton(
        text=wish_text, callback_data=f"wish_toggle:{product.id}"
    )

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
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="⚙️ انتخاب مدل و ثبت استعلام قیمت",
                        callback_data=f"prod_vars:{product.id}",
                    )
                ]
            )
        else:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="📩 ثبت استعلام قیمت / سفارش کاتالوگی",
                        callback_data=f"inquire_prod:{product.id}",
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

    if product.is_variable:
        if product.is_in_stock:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="⚙️ انتخاب مشخصات و تنوع کالا",
                        callback_data=f"prod_vars:{product.id}",
                    )
                ]
            )
        else:
            buttons.append(
                [InlineKeyboardButton(text="❌ کالا ناموجود است", callback_data="noop")]
            )
    elif product.stock_quantity > 0:
        if in_cart_qty == 0:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="➕ افزودن به سبد خرید",
                        callback_data=f"cart_add:{product.id}",
                    )
                ]
            )
        else:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="➖", callback_data=f"cart_sub:{product.id}"
                    ),
                    InlineKeyboardButton(
                        text=f"🛒 {in_cart_qty} عدد در سبد", callback_data="view_cart"
                    ),
                    InlineKeyboardButton(
                        text="➕", callback_data=f"cart_add:{product.id}"
                    ),
                ]
            )
    else:
        buttons.append(
            [InlineKeyboardButton(text="❌ کالا ناموجود است", callback_data="noop")]
        )

    buttons.append([wish_btn])
    buttons.append(
        [
            InlineKeyboardButton(
                text="🛒 تکمیل خرید و پرداخت", callback_data="view_cart"
            ),
            InlineKeyboardButton(
                text="🔙 بازگشت به لیست", callback_data="view_categories"
            ),
        ]
    )

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_cart_keyboard(cart_items: list) -> InlineKeyboardMarkup:
    """Interactive cart controls"""
    buttons = []
    for item in cart_items:
        cart_key = item.get("cart_key", str(item["product_id"]))
        title = item["title"]
        qty = item["quantity"]
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"❌ حذف {title[:15]}", callback_data=f"cart_del:{cart_key}"
                ),
                InlineKeyboardButton(text="➖", callback_data=f"cart_sub:{cart_key}"),
                InlineKeyboardButton(text=f"{qty} عدد", callback_data="noop"),
                InlineKeyboardButton(text="➕", callback_data=f"cart_add:{cart_key}"),
            ]
        )

    if cart_items:
        buttons.append(
            [
                InlineKeyboardButton(
                    text="💳 ثبت سفارش و پرداخت نهایی", callback_data="start_checkout"
                )
            ]
        )
        buttons.append(
            [
                InlineKeyboardButton(
                    text="🗑 خالی کردن کل سبد خرید", callback_data="cart_clear"
                )
            ]
        )

    buttons.append(
        [
            InlineKeyboardButton(
                text="🛍 ادامه خرید و افزودن کالا", callback_data="view_categories"
            )
        ]
    )

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_admin_main_keyboard() -> InlineKeyboardMarkup:
    """Admin dashboard keyboard inside Telegram"""
    admin_login_url = settings.clean_webapp_url.replace("/webapp", "/admin/login")
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📊 آمار فروش و سفارشات", callback_data="admin_stats"
                ),
                InlineKeyboardButton(
                    text="🧾 فیش‌های در انتظار تایید",
                    callback_data="admin_pending_receipts",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="💾 دریافت فایل بکاپ دیتابیس", callback_data="admin_get_backup"
                ),
                InlineKeyboardButton(
                    text="💵 استعلام و تغییر نرخ دلار",
                    callback_data="admin_update_dollar",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⚠️ بررسی کسری انبار", callback_data="admin_stock_alerts"
                ),
                InlineKeyboardButton(
                    text="💳 وضعیت کارت‌های بانکی", callback_data="admin_cards_info"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📢 ارسال گزارش دستی به گروه",
                    callback_data="admin_send_report",
                ),
                InlineKeyboardButton(
                    text="⚙️ تنظیم تاپیک‌های سوپرگروه", callback_data="admin_setup_topics"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🛍 مشاهده نمای مشتری", callback_data="admin_view_as_customer"
                ),
                InlineKeyboardButton(
                    text="🌐 ورود به وب‌پنل مدیریت", url=admin_login_url
                ),
            ],
        ]
    )


def get_shipping_methods_keyboard(methods) -> InlineKeyboardMarkup:
    """Keyboard for selecting a shipping method during checkout"""
    buttons = []
    for sm in methods:
        cost_text = sm.formatted_cost
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"🚚 {sm.title} ({cost_text})",
                    callback_data=f"ship_method:{sm.id}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_currency_keyboard(current_currency: str = "IRT") -> InlineKeyboardMarkup:
    """Keyboard to pick preferred currency"""
    curr = (current_currency or "IRT").upper()
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"{'✅ ' if curr == 'IRT' else ''}🇮🇷 تومان ایران (IRT)",
                    callback_data="set_curr:IRT",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"{'✅ ' if curr == 'USD' else ''}🇺🇸 دلار آمریکا (USD $)",
                    callback_data="set_curr:USD",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"{'✅ ' if curr == 'EUR' else ''}🇪🇺 یورو اروپا (EUR €)",
                    callback_data="set_curr:EUR",
                )
            ],
        ]
    )


def get_international_gateways_keyboard() -> InlineKeyboardMarkup:
    """Keyboard for choosing international payment gateway"""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💎 پرداخت با رمزارز / تتر (Crypto / USDT)",
                    callback_data="gw_choice:CRYPTO_WALLET",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🅿️ پرداخت با پی‌پال (PayPal)", callback_data="gw_choice:PAYPAL"
                )
            ],
            [
                InlineKeyboardButton(
                    text="💳 پرداخت با ویزا کارت (Visa Card)",
                    callback_data="gw_choice:VISA",
                )
            ],
            [
                InlineKeyboardButton(
                    text="💳 پرداخت با مسترکارت (MasterCard)",
                    callback_data="gw_choice:MASTERCARD",
                )
            ],
        ]
    )
