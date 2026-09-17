import json
from fastapi.testclient import TestClient

from main import app
from app.config import settings
from app.models.admin_user import AdminUser, AdminRole
from app.web.auth import hash_password, verify_password


def test_password_hashing():
    """Verify PBKDF2 password hashing and verification."""
    pwd = "SecretPassword123!"
    hashed = hash_password(pwd)
    assert hashed != pwd
    parts = hashed.split("$")
    assert len(parts) == 2
    assert len(parts[0]) == 32  # 16-byte salt in hex
    assert len(parts[1]) == 64  # 32-byte sha256 in hex
    assert verify_password(pwd, hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_admin_role_permissions_logic():
    """Verify permission evaluation in AdminUser model."""
    dev = AdminUser(
        username="dev_test",
        password_hash=hash_password("test"),
        full_name="Dev Test",
        role=AdminRole.DEVELOPER,
        is_active=True,
    )
    assert dev.is_developer is True
    assert dev.has_permission("settings") is True
    assert dev.has_permission("woocommerce") is True
    assert dev.has_permission("admins") is True
    assert dev.has_permission("orders") is True

    store_mgr = AdminUser(
        username="mgr_test",
        password_hash=hash_password("test"),
        full_name="Store Manager Test",
        role=AdminRole.STORE_MANAGER,
        is_active=True,
    )
    assert store_mgr.is_developer is False
    assert store_mgr.has_permission("products") is True
    assert store_mgr.has_permission("orders") is True
    assert store_mgr.has_permission("broadcast") is True
    assert store_mgr.has_permission("settings") is False
    assert store_mgr.has_permission("woocommerce") is False
    assert store_mgr.has_permission("admins") is False

    accountant = AdminUser(
        username="acc_test",
        password_hash=hash_password("test"),
        full_name="Accountant Test",
        role=AdminRole.ACCOUNTANT,
        is_active=True,
    )
    assert accountant.has_permission("receipts") is True
    assert accountant.has_permission("cards") is True
    assert accountant.has_permission("dashboard") is True
    assert accountant.has_permission("products") is False
    assert accountant.has_permission("settings") is False

    fulfillment = AdminUser(
        username="ful_test",
        password_hash=hash_password("test"),
        full_name="Fulfillment Test",
        role=AdminRole.FULFILLMENT,
        is_active=True,
    )
    assert fulfillment.has_permission("orders") is True
    assert fulfillment.has_permission("orders_edit_shipping") is True
    assert fulfillment.has_permission("products_view") is True
    assert fulfillment.has_permission("receipts") is False
    assert fulfillment.has_permission("settings") is False
    assert fulfillment.has_permission("cards") is False

    custom = AdminUser(
        username="cust_test",
        password_hash=hash_password("test"),
        full_name="Custom Test",
        role=AdminRole.CUSTOM,
        permissions_json=json.dumps(["orders", "cards"]),
        is_active=True,
    )
    assert custom.has_permission("orders") is True
    assert custom.has_permission("cards") is True
    assert custom.has_permission("products") is False


def test_rbac_api_workflow():
    """End-to-end integration test of developer login, creating sub-admins, and permission enforcement."""
    with TestClient(app) as client:
        # 1. Developer login (auto-seeds Developer from .env)
        dev_login_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        assert dev_login_res.status_code == 302
        assert "store_admin_session" in dev_login_res.cookies
        dev_cookie = dev_login_res.cookies["store_admin_session"]

        # 2. Developer can access admin list, settings, and woocommerce
        admins_page = client.get(
            "/admin/admins", cookies={"store_admin_session": dev_cookie}
        )
        assert admins_page.status_code == 200
        assert "مدیریت مدیران و سطوح دسترسی" in admins_page.text

        settings_page = client.get(
            "/admin/settings", cookies={"store_admin_session": dev_cookie}
        )
        assert settings_page.status_code == 200

        wc_page = client.get(
            "/admin/woocommerce", cookies={"store_admin_session": dev_cookie}
        )
        assert wc_page.status_code == 200

        # 3. Create an Accountant admin
        acc_user = "acc_finance_test"
        acc_pass = "AccPass789!"
        add_res = client.post(
            "/admin/admins/add",
            data={
                "username": acc_user,
                "password": acc_pass,
                "full_name": "سارا محمدی (حسابدار ارشد)",
                "role": AdminRole.ACCOUNTANT,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )
        assert add_res.status_code == 302

        # 4. Create a Fulfillment admin
        ful_user = "ful_warehouse_test"
        ful_pass = "FulPass456!"
        client.post(
            "/admin/admins/add",
            data={
                "username": ful_user,
                "password": ful_pass,
                "full_name": "رضا اکبری (انبار و ارسال)",
                "role": AdminRole.FULFILLMENT,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )

        # 5. Login as Accountant
        acc_login = client.post(
            "/admin/login",
            data={"username": acc_user, "password": acc_pass},
            follow_redirects=False,
        )
        assert acc_login.status_code == 302
        acc_cookie = acc_login.cookies["store_admin_session"]

        # Accountant can access dashboard, orders, cards
        acc_dash = client.get(
            "/admin/dashboard", cookies={"store_admin_session": acc_cookie}
        )
        assert acc_dash.status_code == 200
        assert "سارا محمدی" in acc_dash.text
        assert "حسابدار و امور مالی" in acc_dash.text

        acc_orders = client.get(
            "/admin/orders", cookies={"store_admin_session": acc_cookie}
        )
        assert acc_orders.status_code == 200

        acc_cards = client.get(
            "/admin/cards", cookies={"store_admin_session": acc_cookie}
        )
        assert acc_cards.status_code == 200

        # Accountant MUST BE BLOCKED from Settings, WooCommerce, and Admin Management
        acc_settings = client.get(
            "/admin/settings", cookies={"store_admin_session": acc_cookie}
        )
        assert acc_settings.status_code == 403

        acc_wc = client.get(
            "/admin/woocommerce", cookies={"store_admin_session": acc_cookie}
        )
        assert acc_wc.status_code == 403

        acc_admins = client.get(
            "/admin/admins", cookies={"store_admin_session": acc_cookie}
        )
        assert acc_admins.status_code == 403

        # 6. Login as Fulfillment
        ful_login = client.post(
            "/admin/login",
            data={"username": ful_user, "password": ful_pass},
            follow_redirects=False,
        )
        assert ful_login.status_code == 302
        # Fulfillment redirects directly to /admin/orders!
        assert ful_login.headers["location"] == "/admin/orders"
        ful_cookie = ful_login.cookies["store_admin_session"]

        # Fulfillment can view orders and products
        ful_orders = client.get(
            "/admin/orders", cookies={"store_admin_session": ful_cookie}
        )
        assert ful_orders.status_code == 200
        assert "رضا اکبری" in ful_orders.text

        ful_prods = client.get(
            "/admin/products", cookies={"store_admin_session": ful_cookie}
        )
        assert ful_prods.status_code == 200

        # Fulfillment CANNOT access Cards, Settings, WooCommerce, Admins, or Broadcast
        assert (
            client.get(
                "/admin/cards", cookies={"store_admin_session": ful_cookie}
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/admin/settings", cookies={"store_admin_session": ful_cookie}
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/admin/broadcast", cookies={"store_admin_session": ful_cookie}
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/admin/admins", cookies={"store_admin_session": ful_cookie}
            ).status_code
            == 403
        )

        # 7. Edit Accountant details and reset password
        # Find Accountant ID
        adm_res = client.get(
            "/admin/admins", cookies={"store_admin_session": dev_cookie}
        )
        assert acc_user in adm_res.text

        # Extract accountant ID from response or toggle by query
        # Let's toggle accountant active state
        # In test, let's toggle user through client
        # We can find acc_user id via API or query
