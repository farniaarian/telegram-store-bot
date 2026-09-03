from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

def get_main_reply_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Standard main bottom menu for quick access"""
    keyboard = [
        [KeyboardButton(text="🛍 مشاهده محصولات و خرید"), KeyboardButton(text="🛒 سبد خرید")],
        [KeyboardButton(text="📦 پیگیری سفارش‌های من"), KeyboardButton(text="📞 پشتیبانی و درباره ما")]
    ]
    if is_admin:
        keyboard.append([KeyboardButton(text="👑 پنل مدیریت (ادمین)")])

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True
    )
