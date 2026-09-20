import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from app.config import settings
from app.database import init_db, engine, get_session_context
from app.bot.bot_instance import bot, dp
from app.bot.handlers import register_all_handlers
from app.services.cache import init_redis, close_redis
from app.services.scheduler import setup_scheduler
from app.services.reporting import ensure_supergroup_topics
from app.web.routes import admin_router
from app.web.routes.webapp import router as webapp_router
from app.web.routes.woocommerce import router as woocommerce_router
from app.web.routes.storefront import router as storefront_router
from app.web.routes.crypto_payments import router as crypto_payments_router
from app.web.routes.bank_sms import router as bank_sms_router
from app.web.routes.customer_auth import router as customer_auth_router
from app.web.middlewares.domain import DomainRoutingMiddleware
from app.web.middlewares.security_headers import SecurityHeadersMiddleware

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("store_bot.main")

bot_task = None
scheduler_instance = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot_task, scheduler_instance
    logger.info("Starting Telegram E-Commerce System...")

    # 1. Initialize Database
    await init_db()
    logger.info("Database initialized successfully.")

    await init_redis()

    if settings.SECRET_KEY == "supersecretkey-change-me-in-production-123456789":
        logger.warning(
            "!!! SECURITY WARNING: Using default SECRET_KEY. Change this in .env for production to prevent session forgery !!!"
        )

    if settings.WEB_ADMIN_PASSWORD == "adminpassword123":
        logger.warning(
            "!!! SECURITY WARNING: Using default WEB_ADMIN_PASSWORD. Change this in .env for production to protect admin panel !!!"
        )

    if settings.REDIS_PASSWORD in ["changeme_redis_strong_password", ""]:
        logger.warning(
            "!!! SECURITY WARNING: Using default or empty REDIS_PASSWORD. Set a strong password in .env !!!"
        )

    # 2. Register Bot Handlers
    register_all_handlers(dp)

    # 3. Check Telegram Bot connectivity
    can_start_bot = False
    if settings.BOT_TOKEN and not settings.BOT_TOKEN.startswith("1234567890:ABCdef"):
        try:
            bot_info = await bot.get_me()
            logger.info(
                f"Connected to Telegram Bot: @{bot_info.username} ({bot_info.first_name})"
            )
            can_start_bot = True

            # Attempt auto-creation of forum topics if supergroup configured
            async with get_session_context() as session:
                await ensure_supergroup_topics(bot, session)

            # Configure Telegram Chat Menu Button to open Mini App (only valid with HTTPS)
            if settings.WEBAPP_URL.strip().startswith("https://"):
                try:
                    from aiogram.types import MenuButtonWebApp, WebAppInfo

                    await bot.set_chat_menu_button(
                        menu_button=MenuButtonWebApp(
                            text="فروشگاه 🛍",
                            web_app=WebAppInfo(url=settings.clean_webapp_url),
                        )
                    )
                    logger.info(
                        "Telegram Chat Menu Button configured with Mini App URL."
                    )
                except Exception as e:
                    logger.warning(f"Could not set Telegram chat menu button: {e}")
            else:
                logger.info(
                    f"WEBAPP_URL ({settings.WEBAPP_URL}) is HTTP. Telegram MenuButtonWebApp requires HTTPS. Skipping menu button until SSL domain is configured."
                )

        except Exception as e:
            logger.warning(
                f"Could not connect to Telegram with BOT_TOKEN: {e}. Bot polling will be paused until a valid token is set in .env"
            )
    else:
        logger.info(
            "Default placeholder BOT_TOKEN detected. Please set your real BOT_TOKEN in .env to enable Telegram interactions."
        )

    # 4. Start Scheduler
    try:
        scheduler_instance = setup_scheduler(bot)
    except Exception as e:
        logger.warning(f"Could not start scheduler: {e}")

    # 5. Start Bot Polling in background task
    if can_start_bot:
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            logger.info("Purged Telegram webhook & pending updates backlog.")
        except Exception as e:
            logger.warning(f"Could not purge pending updates: {e}")

        bot_task = asyncio.create_task(
            dp.start_polling(bot, handle_signals=False, drop_pending_updates=True)
        )
        logger.info("Telegram Bot polling started with drop_pending_updates=True.")

    yield

    # Shutdown
    logger.info("Shutting down services...")
    if bot_task:
        bot_task.cancel()
        try:
            await bot_task
        except asyncio.CancelledError:
            pass

    if scheduler_instance and scheduler_instance.running:
        scheduler_instance.shutdown(wait=False)

    try:
        await bot.session.close()
    except Exception:
        logger.info("Polling stopped.")

    await engine.dispose()
    await close_redis()
    logger.info("Shutdown complete.")


app = FastAPI(
    title="Telegram Store Bot & Web Management Panel",
    description="Containerized Telegram E-Commerce Bot with live USD pricing, Round-Robin card payments, and Supergroup reporting.",
    version="1.0.0",
    lifespan=lifespan,
)

# Security & Domain Routing Middlewares
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(DomainRoutingMiddleware)

# Mount Static Files & Uploads
STATIC_DIR = Path(__file__).resolve().parent / "app" / "web" / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/uploads", StaticFiles(directory=str(settings.UPLOAD_DIR)), name="uploads")

# Include Admin Panel Routes
app.include_router(admin_router)

# Include Telegram Mini App Routes
app.include_router(webapp_router)

# Include WooCommerce Integration Routes
app.include_router(woocommerce_router)

# Include Public SEO-Friendly Storefront Routes
app.include_router(storefront_router)

# Include Customer Telegram Auth & Account Routes
app.include_router(customer_auth_router)

# Include Automated Crypto Gateway Webhooks & Callbacks
app.include_router(crypto_payments_router)

# Include Bank SMS Auto-Verification Webhook
app.include_router(bank_sms_router)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app", host=settings.WEB_HOST, port=settings.WEB_PORT, reload=False
    )
