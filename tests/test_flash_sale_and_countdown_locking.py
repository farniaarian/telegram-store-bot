from fastapi.testclient import TestClient
from datetime import datetime, timezone, timedelta
from main import app
from app.config import settings
from app.database import get_session_context
from app.models.product import Product, Category


def test_flash_sale_and_countdown_locking_sync():
    with TestClient(app) as client:
        # 1. Login as admin
        login_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        assert login_res.status_code == 302
        admin_cookie = login_res.cookies["store_admin_session"]

        # 2. Add product with upcoming launch timer
        future_str = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M")
        add_res = client.post(
            "/admin/products/add",
            data={
                "title": "گوشی اختصاصی پیش‌خرید تست",
                "product_type": "simple",
                "fixed_price_irr": 5000000,
                "compare_at_price_irr": 6000000,
                "sale_starts_at": future_str,
                "stock_quantity": 10,
                "is_active": "true",
            },
            cookies={"store_admin_session": admin_cookie},
            follow_redirects=False,
        )
        assert add_res.status_code in (302, 303)

        # 3. Add regular product
        add_res2 = client.post(
            "/admin/products/add",
            data={
                "title": "هدفون بلوتوثی عادی تست",
                "product_type": "simple",
                "fixed_price_irr": 1000000,
                "stock_quantity": 10,
                "is_active": "true",
            },
            cookies={"store_admin_session": admin_cookie},
            follow_redirects=False,
        )
        assert add_res2.status_code in (302, 303)

        # 4. Query flash sale data
        fs_data_res = client.get(
            "/admin/products/flash-sale/data",
            cookies={"store_admin_session": admin_cookie},
        )
        assert fs_data_res.status_code == 200
        items = fs_data_res.json()["items"]
        assert len(items) >= 1
        upcoming_item = next(it for it in items if "پیش‌خرید" in it["title"])
        assert upcoming_item["is_sale_upcoming"] is True
        p_upcoming_id = upcoming_item["id"]

        # Find regular item id
        regular_item = next((it for it in items if "هدفون" in it["title"]), None)
        if not regular_item:
            # Query products list
            prods_res = client.get(
                "/admin/products",
                cookies={"store_admin_session": admin_cookie},
            )
            # Apply quick flash sale on p_upcoming_id or another
            pass

        # 5. Test Quick Save endpoint
        qs_res = client.post(
            "/admin/products/flash-sale/quick-save",
            json={
                "product_id": p_upcoming_id,
                "compare_at_price_irr": 7000000,
                "discounted_price_irr": 4800000,
                "remove_sale": False,
            },
            cookies={"store_admin_session": admin_cookie},
        )
        assert qs_res.status_code == 200
        assert qs_res.json()["success"] is True

        # 6. Test Storefront Order Locking: order on upcoming product MUST be rejected with 400!
        order_res = client.post(
            "/api/store/order",
            json={
                "items": [{"product_id": p_upcoming_id, "quantity": 1}],
                "customer_name": "تستر سامانه",
                "phone": "09121234567",
                "address": "تهران، میدان ونک",
            },
        )
        assert order_res.status_code == 400
        assert "هنوز آغاز نشده است" in order_res.json()["detail"]

        # 7. Test WebApp Order Locking: order on upcoming product MUST be rejected with 400!
        wa_order_res = client.post(
            "/api/webapp/order",
            json={
                "items": [{"product_id": p_upcoming_id, "quantity": 1}],
                "customer_name": "تستر وب‌اپ",
                "phone": "09121234567",
                "address": "تهران، خیابان تست",
            },
        )
        assert wa_order_res.status_code == 400
        assert "هنوز آغاز نشده است" in wa_order_res.json()["detail"]

        # 8. Test Bulk Apply and Remove
        bulk_res = client.post(
            "/admin/products/flash-sale/bulk-apply",
            json={
                "product_ids": [p_upcoming_id],
                "discount_percent": 25,
                "remove_sale": False,
            },
            cookies={"store_admin_session": admin_cookie},
        )
        assert bulk_res.status_code == 200

        # Remove sale
        remove_res = client.post(
            "/admin/products/flash-sale/bulk-apply",
            json={
                "product_ids": [p_upcoming_id],
                "remove_sale": True,
            },
            cookies={"store_admin_session": admin_cookie},
        )
        assert remove_res.status_code == 200
