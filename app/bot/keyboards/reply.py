from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
from app.config import settings

def get_main_reply_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Standard main bottom menu for quick access"""
    keyboard = [
        [
            KeyboardButton(
                text="📱 فروشگاه آنلاین (Mini App)",
                web_app=WebAppInfo(url=f"{settings.WEBAPP_URL}/webapp")
            )
        ],
        [KeyboardButton(text="🛍 کاتالوگ محصولات"), KeyboardButton(text="🔍 جستجوی کالا")],
        [KeyboardButton(text="🛒 سبد خرید"), KeyboardButton(text="📦 پیگیری سفارش‌ها")],
        [KeyboardButton(text="💱 تغییر واحد پول (ارز)"), KeyboardButton(text="📞 پشتیبانی و درباره ما")]
    ]
    if is_admin:
        keyboard.append([KeyboardButton(text="👑 پنل مدیریت (ادمین)")])

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True
    )
