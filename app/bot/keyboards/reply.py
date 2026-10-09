from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
from app.config import settings

def get_main_reply_keyboard(is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Standard main bottom menu for international customers"""
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    if is_https:
        tma_btn = KeyboardButton(
            text="📱 Online Store (Mini App)",
            web_app=WebAppInfo(url=settings.clean_webapp_url)
        )
    else:
        tma_btn = KeyboardButton(text="📱 Online Store (Mini App)")

    keyboard = [
        [tma_btn],
        [
            KeyboardButton(text="💬 Online Support & Tickets"),
            KeyboardButton(text="📦 Track Orders"),
        ],
        [
            KeyboardButton(text="🔐 Login & Magic Link"),
            KeyboardButton(text="💰 My Wallet"),
        ],
        [
            KeyboardButton(text="👥 Referrals & Rewards"),
            KeyboardButton(text="📞 Support & Contact"),
        ],
    ]
    if is_admin:
        keyboard.append([KeyboardButton(text="👑 Admin Dashboard")])

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True
    )

def get_admin_reply_keyboard() -> ReplyKeyboardMarkup:
    """Persistent bottom keyboard dedicated for store administrators"""
    keyboard = [
        [
            KeyboardButton(text="👑 Admin Dashboard"),
            KeyboardButton(text="📊 Real-Time Sales Stats")
        ],
        [
            KeyboardButton(text="⏳ Pending Orders & Payments"),
            KeyboardButton(text="💾 Download Database Backup")
        ],
        [
            KeyboardButton(text="💵 Exchange Rates & FX"),
            KeyboardButton(text="⚠️ Low Inventory Alerts")
        ],
        [
            KeyboardButton(text="🛍 View Customer Storefront"),
            KeyboardButton(text="🆔 My Telegram ID (/myid)")
        ]
    ]
    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
        is_persistent=True
    )
