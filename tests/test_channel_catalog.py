import re
import pytest
from fastapi.testclient import TestClient

from main import app
from app.config import settings
from app.models.admin_user import AdminUser, AdminRole
from app.models.product import Product, Category
from app.web.auth import hash_password
from app.services.channel import (
    clean_hashtag,
    clean_caption_text,
    format_channel_product_post,
    get_channel_config,
    set_channel_config
)
from app.database import get_session_context


def test_clean_hashtag():
    """Verify hashtag formatting cleans spaces and symbols."""
    assert clean_hashtag("غذای خشک گربه") == "#غذای_خشک_گربه"
    assert clean_hashtag("Royal Canin - Maxi") == "#Royal_Canin_Maxi"
    assert clean_hashtag("پرمیوم!") == "#پرمیوم"
    assert clean_hashtag("") == ""
    assert clean_hashtag(None) == ""


def test_clean_caption_text():
    """Verify HTML stripping and newline formatting in caption text."""
    raw = "<p>غذای کامل سگ.<br>مناسب برای نژاد متوسط.</p><p>دارای امگا ۳.</p>"
    cleaned = clean_caption_text(raw)
    assert "<p>" not in cleaned
    assert "<br>" not in cleaned
    assert "غذای کامل سگ." in cleaned
    assert "دارای امگا ۳." in cleaned


def test_format_channel_product_post_no_price():
    """
    CRITICAL TEST: Ensure Telegram Channel post includes:
    - Product title
    - Clean description
    - Hashtags for brand, category, tags
    - Direct Mini App link
    - AND STRICTLY ZERO PRICE (no mention of IRR, Toman, or USD).
    """
    cat = Category(id=1, name="غذای خشک گربه")
    prod = Product(
        id=99,
        title="غذای گربه رویال کنین مدل ایندور",
        description="غذای خشک مخصوص گربه‌های داخل خانه و کم‌تحرک با قابلیت هضم بالا.",
        brand="Royal Canin",
        tags="پرمیوم, اورجینال, گربه بالغ",
        base_price_usd=25.0,
        current_price_irr=2250000,
        wholesale_price_irr=1900000,
        category=cat
    )

    caption, keyboard, mini_app_url = format_channel_product_post(
        product=prod,
        bot_username="ManeliPetBot",
        app_short_name="shop",
        webapp_url="https://shop.maneli.pet/webapp"
    )

    # 1. Verify Title
    assert "🐾 <b>غذای گربه رویال کنین مدل ایندور</b>" in caption

    # 2. Verify Description
    assert "غذای خشک مخصوص گربه‌های داخل خانه" in caption

    # 3. Verify Hashtags
    assert "#دسته_غذای_خشک_گربه" in caption
    assert "#برند_Royal_Canin" in caption
    assert "#پرمیوم" in caption
    assert "#اورجینال" in caption

    # 4. Verify Direct Mini App link
    assert "https://t.me/ManeliPetBot/shop?startapp=prod_99" in caption
    assert mini_app_url == "https://t.me/ManeliPetBot/shop?startapp=prod_99"

    # Verify Inline Keyboard
    assert len(keyboard.inline_keyboard) >= 1
    assert keyboard.inline_keyboard[0][0].text == "🛍️ ثبت سفارش در مینی‌اپ"
    assert keyboard.inline_keyboard[0][0].url == "https://t.me/ManeliPetBot/shop?startapp=prod_99"

    # 5. STRICTLY NO PRICE
    assert "تومان" not in caption
    assert "ریال" not in caption
    assert "قیمت" not in caption
    assert "25.0" not in caption
    assert "2250000" not in caption
    assert "1900000" not in caption
    assert "USD" not in caption


def test_channel_config_persistence():
    """Verify channel configuration saving and retrieval."""
    import asyncio
    async def _run():
        async with get_session_context() as session:
            await set_channel_config(
                session=session,
                channel_id="@test_petshop_channel",
                auto_post=True,
                bot_username="TestStoreBot",
                app_short_name="store"
            )

            conf = await get_channel_config(session)
            assert conf["channel_id"] == "@test_petshop_channel"
            assert conf["auto_post"] is True
            assert conf["bot_username"] == "TestStoreBot"
            assert conf["app_short_name"] == "store"

    asyncio.run(_run())


def test_channel_web_routes_and_rbac():
    """
    Verify access control for /admin/channel:
    - Developer has access (200)
    - Store Manager has access (200)
    - Accountant is FORBIDDEN (403)
    - Fulfillment is FORBIDDEN (403)
    """
    with TestClient(app) as client:
        # 1. Login Developer
        dev_res = client.post(
            "/admin/login",
            data={"username": settings.WEB_ADMIN_USERNAME, "password": settings.WEB_ADMIN_PASSWORD},
            follow_redirects=False
        )
        assert dev_res.status_code == 302
        dev_cookie = dev_res.cookies["store_admin_session"]

        # Developer can access channel page
        page = client.get("/admin/channel", cookies={"store_admin_session": dev_cookie})
        assert page.status_code == 200
        assert "اتصال کانال تلگرام" in page.text

        # 2. Create Store Manager, Accountant, and Fulfillment sub-admins
        mgr_user = "test_mgr_channel"
        mgr_pass = "MgrPass123!"
        client.post(
            "/admin/admins/add",
            data={
                "username": mgr_user,
                "password": mgr_pass,
                "full_name": "مدیر فروشگاه تست",
                "role": AdminRole.STORE_MANAGER
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False
        )

        acc_user = "test_acc_channel"
        acc_pass = "AccPass123!"
        client.post(
            "/admin/admins/add",
            data={
                "username": acc_user,
                "password": acc_pass,
                "full_name": "حسابدار تست",
                "role": AdminRole.ACCOUNTANT
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False
        )

        ful_user = "test_ful_channel"
        ful_pass = "FulPass123!"
        client.post(
            "/admin/admins/add",
            data={
                "username": ful_user,
                "password": ful_pass,
                "full_name": "انباردار تست",
                "role": AdminRole.FULFILLMENT
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False
        )

        # 3. Store Manager LOGIN -> MUST HAVE ACCESS TO /admin/channel
        mgr_login = client.post(
            "/admin/login",
            data={"username": mgr_user, "password": mgr_pass},
            follow_redirects=False
        )
        assert mgr_login.status_code == 302
        mgr_cookie = mgr_login.cookies["store_admin_session"]

        mgr_channel = client.get("/admin/channel", cookies={"store_admin_session": mgr_cookie})
        assert mgr_channel.status_code == 200
        assert "اتصال کانال تلگرام" in mgr_channel.text

        # 4. Accountant LOGIN -> MUST BE 403 FORBIDDEN
        acc_login = client.post(
            "/admin/login",
            data={"username": acc_user, "password": acc_pass},
            follow_redirects=False
        )
        assert acc_login.status_code == 302
        acc_cookie = acc_login.cookies["store_admin_session"]

        acc_channel = client.get("/admin/channel", cookies={"store_admin_session": acc_cookie})
        assert acc_channel.status_code == 403

        # 5. Fulfillment LOGIN -> MUST BE 403 FORBIDDEN
        ful_login = client.post(
            "/admin/login",
            data={"username": ful_user, "password": ful_pass},
            follow_redirects=False
        )
        assert ful_login.status_code == 302
        ful_cookie = ful_login.cookies["store_admin_session"]

        ful_channel = client.get("/admin/channel", cookies={"store_admin_session": ful_cookie})
        assert ful_channel.status_code == 403

        # 6. Save channel settings via Store Manager
        save_res = client.post(
            "/admin/channel/settings",
            data={
                "channel_id": "@maneli_official_shop",
                "auto_post": "true",
                "bot_username": "ManeliPetBot",
                "app_short_name": "shop"
            },
            cookies={"store_admin_session": mgr_cookie},
            follow_redirects=False
        )
        assert save_res.status_code == 302
        assert "/admin/channel" in save_res.headers["location"]
