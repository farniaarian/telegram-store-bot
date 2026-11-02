from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
from app.config import settings


def get_main_reply_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Standard main bottom menu for customers"""
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    if is_https:
        tma_btn = KeyboardButton(
            text="🍱 سفارش ناهار و منوی هفتگی (Mini App)",
            web_app=WebAppInfo(url=settings.clean_webapp_url),
        )
    else:
        # Fallback text button so Telegram doesn't crash on HTTP/localhost
        tma_btn = KeyboardButton(text="🍱 سفارش ناهار و منوی هفتگی (Mini App)")

    keyboard = [
        [tma_btn],
        [
            KeyboardButton(text="💬 پشتیبانی و تیکت آنلاین"),
            KeyboardButton(text="📦 پیگیری سفارش‌ها"),
        ],
        [
            KeyboardButton(text="🔐 احراز هویت و ورود به سایت"),
            KeyboardButton(text="💰 کیف پول من"),
        ],
        [
            KeyboardButton(text="👥 زیرمجموعه‌گیری و درآمد"),
            KeyboardButton(text="📞 تماس و درباره ما"),
        ],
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
    ]
    if settings.STORE_CURRENCY == "IRT":
        keyboard.append([
            KeyboardButton(text="💵 استعلام نرخ ارز و سود"),
            KeyboardButton(text="⚠️ هشدار کسری موجودی انبار"),
        ])
    else:
        keyboard.append([
            KeyboardButton(text="⚠️ هشدار کسری موجودی انبار"),
            KeyboardButton(text="🛍 مشاهده نمای مشتری"),
        ])

    if settings.STORE_CURRENCY == "IRT":
        keyboard.append([
            KeyboardButton(text="🛍 مشاهده نمای مشتری"),
            KeyboardButton(text="🆔 شناسه اکانت من (/myid)"),
        ])
    else:
        keyboard.append([
            KeyboardButton(text="🆔 شناسه اکانت من (/myid)"),
        ])

    return ReplyKeyboardMarkup(
        keyboard=keyboard, resize_keyboard=True, is_persistent=True
    )
