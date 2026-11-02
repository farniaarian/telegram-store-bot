import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from aiogram import Bot

from app.config import settings
from app.database import get_session_context
from app.services.currency import (
    fetch_live_rate_by_currency,
    update_all_product_prices,
    get_extended_pricing_config,
)
from app.services.reporting import send_daily_sales_report, send_monthly_sales_report
from app.services.backup import send_daily_backup_to_telegram

logger = logging.getLogger("store_bot.scheduler")

scheduler = AsyncIOScheduler()


async def job_daily_database_backup(bot: Bot):
    """Creates database backup and sends file to Supergroup every night"""
    logger.info("Running scheduled daily database backup...")
    try:
        await send_daily_backup_to_telegram(bot)
    except Exception as e:
        logger.error(f"Error during daily database backup: {e}")


async def job_daily_currency_update(bot: Bot):
    """Fetches live rate (USD or AED) and recalculates product prices every morning based on settings"""
    if settings.STORE_CURRENCY != "IRT":
        logger.info(
            f"Store currency is {settings.STORE_CURRENCY} (international/fixed pricing). "
            f"Daily Toman currency update job is bypassed."
        )
        return

    logger.info("Running scheduled daily currency update...")
    try:
        async with get_session_context() as session:
            conf = await get_extended_pricing_config(session)
            if not conf["auto_update_enabled"]:
                logger.info(
                    "Auto currency update is disabled in settings. Skipping daily job."
                )
                return

            base_curr = conf["base_currency"]
            custom_url = conf.get("custom_api_url") or None
            new_rate = await fetch_live_rate_by_currency(
                currency_code=base_curr, custom_url=custom_url
            )

            if not new_rate:
                logger.warning(
                    f"Could not fetch live rate for {base_curr}. Skipping scheduled price update."
                )
                return

            count = await update_all_product_prices(
                session=session,
                new_rate=new_rate,
                target_currency=base_curr,
                force=False,  # Respects rate_change_threshold
            )
            logger.info(
                f"Scheduled currency update complete for {base_curr}. "
                f"Rate: {new_rate:,.1f} Toman. Updated: {count} items."
            )
    except Exception as e:
        logger.error(f"Error during scheduled currency update: {e}")


async def job_daily_sales_report(bot: Bot):
    """Sends daily sales report to Supergroup at the end of the day"""
    logger.info("Running scheduled daily sales report...")
    try:
        async with get_session_context() as session:
            await send_daily_sales_report(bot, session)
    except Exception as e:
        logger.error(f"Error during scheduled daily sales report: {e}")


async def job_monthly_sales_report(bot: Bot):
    """Sends monthly sales report to Supergroup on the 1st of each month"""
    logger.info("Running scheduled monthly sales report...")
    try:
        async with get_session_context() as session:
            await send_monthly_sales_report(bot, session)
    except Exception as e:
        logger.error(f"Error during scheduled monthly sales report: {e}")


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    """Configures and starts APScheduler jobs"""
    # 1. Morning currency update (only for IRT stores with dynamic Toman exchange rates)
    if settings.STORE_CURRENCY == "IRT":
        scheduler.add_job(
            job_daily_currency_update,
            trigger=CronTrigger(
                hour=settings.DAILY_UPDATE_HOUR, minute=settings.DAILY_UPDATE_MINUTE
            ),
            args=[bot],
            id="daily_currency_update",
            replace_existing=True,
            misfire_grace_time=3600,
        )

    # 2. Daily sales report at 23:55
    scheduler.add_job(
        job_daily_sales_report,
        trigger=CronTrigger(hour=23, minute=55),
        args=[bot],
        id="daily_sales_report",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    # 3. Daily database backup at 23:58
    scheduler.add_job(
        job_daily_database_backup,
        trigger=CronTrigger(hour=23, minute=58),
        args=[bot],
        id="daily_database_backup",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    # 4. Monthly sales report on day 1 of month at 00:05
    scheduler.add_job(
        job_monthly_sales_report,
        trigger=CronTrigger(day=1, hour=0, minute=5),
        args=[bot],
        id="monthly_sales_report",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    scheduler.start()
    logger.info(
        f"Scheduler started with jobs: Daily USD at {settings.DAILY_UPDATE_HOUR:02d}:{settings.DAILY_UPDATE_MINUTE:02d}, Daily Report at 23:55"
    )
    return scheduler
