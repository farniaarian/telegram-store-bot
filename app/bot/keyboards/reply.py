from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
from app.config import settings


def get_main_reply_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Standard main bottom menu for customers"""
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    if is_https:
        tma_btn = KeyboardButton(
            text="📱 فروشگاه آنلاین (Mini App)",
            web_app=WebAppInfo(url=settings.clean_webapp_url),
        )
    else:
        # Fallback text button so Telegram doesn't crash on HTTP/localhost
        tma_btn = KeyboardButton(text="📱 فروشگاه آنلاین (Mini App)")

    keyboard = [
        [tma_btn],
        [
            KeyboardButton(text="🛍 کاتالوگ محصولات"),
            KeyboardButton(text="🔍 جستجوی کالا"),
        ],
        [KeyboardButton(text="🛒 سبد خرید"), KeyboardButton(text="❤️ علاقه‌مندی‌ها")],
        [
            KeyboardButton(text="📦 پیگیری سفارش‌ها"),
            KeyboardButton(text="💰 کیف پول من"),
        ],
        [
            KeyboardButton(text="👥 زیرمجموعه‌گیری و درآمد"),
            KeyboardButton(text="💱 تغییر واحد پول (ارز)"),
        ],
        [KeyboardButton(text="📞 پشتیبانی و درباره ما")],
    ]
    if is_admin:
        keyboard.append([KeyboardButton(text="👑 ورود به پنل مدیریت فروشگاه")])

    return ReplyKeyboardMarkup(
        keyboard=keyboard, resize_keyboard=True, is_persistent=True
    )


def get_admin_reply_keyboard() -> ReplyKeyboardMarkup:
    """Persistent bottom keyboard dedicated for store administrators"""
    keyboard = [
        [
            KeyboardButton(text="👑 پنل مدیریت فروشگاه"),
            KeyboardButton(text="📊 آمار لحظه‌ای فروش"),
        ],
        [
            KeyboardButton(text="⏳ فیش‌های در انتظار بررسی"),
            KeyboardButton(text="💾 دانلود فوری بکاپ دیتابیس"),
        ],
        [
            KeyboardButton(text="💵 استعلام نرخ ارز و سود"),
            KeyboardButton(text="⚠️ هشدار کسری موجودی انبار"),
        ],
        [
            KeyboardButton(text="🛍 مشاهده نمای مشتری"),
            KeyboardButton(text="🆔 شناسه اکانت من (/myid)"),
        ],
    ]
    return ReplyKeyboardMarkup(
        keyboard=keyboard, resize_keyboard=True, is_persistent=True
    )
