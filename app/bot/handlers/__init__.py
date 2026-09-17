from aiogram import Dispatcher
from app.bot.handlers.start import router as start_router
from app.bot.handlers.catalog import router as catalog_router
from app.bot.handlers.cart import router as cart_router
from app.bot.handlers.checkout import router as checkout_router
from app.bot.handlers.my_orders import router as my_orders_router
from app.bot.handlers.admin import router as admin_router
from app.bot.handlers.group_approval import router as group_approval_router
from app.bot.handlers.wallet_referral import router as wallet_referral_router

_handlers_registered = False


def register_all_handlers(dp: Dispatcher):
    """Registers all bot routers in optimal order (idempotent)"""
    global _handlers_registered
    if _handlers_registered:
        return

    dp.include_router(start_router)
    dp.include_router(admin_router)
    dp.include_router(group_approval_router)
    dp.include_router(wallet_referral_router)
    dp.include_router(catalog_router)
    dp.include_router(cart_router)
    dp.include_router(checkout_router)
    dp.include_router(my_orders_router)
    _handlers_registered = True
