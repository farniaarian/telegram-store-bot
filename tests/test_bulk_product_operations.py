from fastapi.testclient import TestClient
from main import app
from app.config import settings


def test_bulk_product_operations_flow():
    with TestClient(app) as client:
        # 1. Login as developer
        login_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        assert login_res.status_code == 302
        dev_cookie = login_res.cookies["store_admin_session"]

        # 2. Add 3 test products
        created_ids = []
        for i in range(1, 4):
            add_res = client.post(
                "/admin/products/add",
                data={
                    "title": f"کالای بالک تست شماره {i}",
                    "brand": "برند تست",
                    "product_type": "simple",
                    "base_price_usd": 10.0 * i,
                    "stock_quantity": 20,
                    "low_stock_threshold": 5,
                    "description": f"توضیحات کالای {i}",
                },
                cookies={"store_admin_session": dev_cookie},
                follow_redirects=False,
            )
            assert add_res.status_code == 302

        # Verify created products exist
        list_res = client.get(
            "/admin/products", cookies={"store_admin_session": dev_cookie}
        )
        assert list_res.status_code == 200
        for i in range(1, 4):
            assert f"کالای بالک تست شماره {i}" in list_res.text

        import re

        matches = re.findall(r"openEditProductModal\((\d+)\)", list_res.text)
        assert len(matches) >= 3
        # Pick the 3 most recently added product IDs
        target_ids = [int(m) for m in matches[:3]]
        prod_1, prod_2, prod_3 = target_ids[2], target_ids[1], target_ids[0]

        # 3. Test Bulk Price Increase (+10%) on Base Currency
        adj_res = client.post(
            "/admin/products/bulk-action",
            json={
                "action": "adjust_price",
                "product_ids": [prod_1, prod_2],
                "percent": 10.0,
                "price_target": "base_currency",
                "include_variations": True,
            },
            cookies={"store_admin_session": dev_cookie},
        )
        assert adj_res.status_code == 200
        data = adj_res.json()
        assert data["success"] is True
        assert data["affected_count"] == 2

        # Check product 1 updated base price
        data_p1 = client.get(
            f"/admin/products/{prod_1}/data",
            cookies={"store_admin_session": dev_cookie},
        ).json()
        # Initial was 10.0 -> +10% is 11.0
        assert abs(data_p1["base_price_usd"] - 11.0) < 0.05

        # 4. Test Bulk Price Decrease (-5%) on Toman directly
        initial_toman_p2 = client.get(
            f"/admin/products/{prod_2}/data",
            cookies={"store_admin_session": dev_cookie},
        ).json()["current_price_irr"]
        adj_toman_res = client.post(
            "/admin/products/bulk-action",
            json={
                "action": "adjust_price",
                "product_ids": [prod_2],
                "percent": -10.0,
                "price_target": "toman",
                "include_variations": True,
            },
            cookies={"store_admin_session": dev_cookie},
        )
        assert adj_toman_res.status_code == 200
        new_toman_p2 = client.get(
            f"/admin/products/{prod_2}/data",
            cookies={"store_admin_session": dev_cookie},
        ).json()["current_price_irr"]
        assert new_toman_p2 < initial_toman_p2

        # 5. Test Bulk Status Toggle (Inactive then Active)
        toggle_res = client.post(
            "/admin/products/bulk-action",
            json={
                "action": "toggle_status",
                "product_ids": [prod_1, prod_2, prod_3],
                "status": "inactive",
            },
            cookies={"store_admin_session": dev_cookie},
        )
        assert toggle_res.status_code == 200
        for pid in [prod_1, prod_2, prod_3]:
            p_data = client.get(
                f"/admin/products/{pid}/data",
                cookies={"store_admin_session": dev_cookie},
            ).json()
            assert p_data["is_active"] is False

        toggle_active = client.post(
            "/admin/products/bulk-action",
            json={
                "action": "toggle_status",
                "product_ids": [prod_1, prod_2, prod_3],
                "status": "active",
            },
            cookies={"store_admin_session": dev_cookie},
        )
        assert toggle_active.status_code == 200
        for pid in [prod_1, prod_2, prod_3]:
            p_data = client.get(
                f"/admin/products/{pid}/data",
                cookies={"store_admin_session": dev_cookie},
            ).json()
            assert p_data["is_active"] is True

        # 6. Test Bulk Delete
        del_res = client.post(
            "/admin/products/bulk-action",
            json={"action": "delete", "product_ids": [prod_1, prod_2, prod_3]},
            cookies={"store_admin_session": dev_cookie},
        )
        assert del_res.status_code == 200
        del_data = del_res.json()
        assert del_data["success"] is True
        assert del_data["affected_count"] == 3

        # Verify they no longer exist
        for pid in [prod_1, prod_2, prod_3]:
            get_missing = client.get(
                f"/admin/products/{pid}/data",
                cookies={"store_admin_session": dev_cookie},
            )
            assert get_missing.status_code == 404


def test_bulk_unauthorized_access():
    with TestClient(app) as client:
        res = client.post(
            "/admin/products/bulk-action",
            json={"action": "delete", "product_ids": [1, 2]},
            follow_redirects=False,
        )
        assert res.status_code in (302, 307, 401, 403)


def test_bulk_delete_with_order_items_and_variations():
    import asyncio
    from app.database import AsyncSessionLocal
    from app.models.product import Product, ProductVariation
    from app.models.order import Order, OrderItem
    from app.models.user import User

    async def setup_data():
        async with AsyncSessionLocal() as session:
            # 1. Create product with variation
            p = Product(
                title="کالای تستی متصل به سفارش",
                product_type="variable",
                current_price_irr=50000,
                wc_product_id=999991,
            )
            session.add(p)
            await session.flush()

            v = ProductVariation(
                product_id=p.id,
                title="سایز بزرگ",
                current_price_irr=60000,
                stock_quantity=10,
            )
            session.add(v)
            await session.flush()

            # 2. Create User and Order with OrderItem referencing p and v
            import time, random
            unique_uid = int(time.time() * 1000) % 1000000000 + random.randint(10000, 99999)
            user = User(
                telegram_id=unique_uid,
                username=f"test_bulk_del_{unique_uid}",
            )
            session.add(user)
            await session.flush()

            order = Order(
                user_id=user.id,
                order_number=f"ORD-TEST-BULK-DEL-{unique_uid}",
                total_amount_irr=60000,
                status="pending",
            )
            session.add(order)
            await session.flush()

            item = OrderItem(
                order_id=order.id,
                product_id=p.id,
                variation_id=v.id,
                product_title="کالای تستی متصل به سفارش",
                variation_title="سایز بزرگ",
                unit_price_irr=60000,
                total_price_irr=60000,
                quantity=1,
            )
            session.add(item)
            await session.commit()
            return p.id, v.id, item.id

    pid, vid, item_id = asyncio.run(setup_data())

    with TestClient(app) as client:
        login_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        dev_cookie = login_res.cookies["store_admin_session"]

        # Call bulk delete
        del_res = client.post(
            "/admin/products/bulk-action",
            json={"action": "delete", "product_ids": [pid]},
            cookies={"store_admin_session": dev_cookie},
        )
        assert del_res.status_code == 200
        assert del_res.json()["success"] is True

        # Verify product is deleted
        get_res = client.get(
            f"/admin/products/{pid}/data",
            cookies={"store_admin_session": dev_cookie},
        )
        assert get_res.status_code == 404

        # Verify OrderItem still exists, but product_id and variation_id are nullified
        async def verify_order_item():
            async with AsyncSessionLocal() as session:
                oi = await session.get(OrderItem, item_id)
                assert oi is not None
                assert oi.product_id is None
                assert oi.variation_id is None
                assert oi.product_title == "کالای تستی متصل به سفارش"

                v_check = await session.get(ProductVariation, vid)
                assert v_check is None

        asyncio.run(verify_order_item())


def test_import_products_excel_no_id_collision_all_rows_preserved():
    """
    Verify that importing a CSV with non-sequential or reordered IDs (e.g. 50, 20, 5, 2)
    imports 100% of rows without colliding with auto-increment IDs and overwriting rows.
    """
    import io
    csv_content = (
        "کد محصول (ID);عنوان کالا;نوع محصول;دسته;قیمت پایه ($);موجودی انبار\n"
        "50;کالای تستی شماره پنجاه;ساده (واحد);عمومی;10.0;10\n"
        "20;کالای تستی شماره بیست;ساده (واحد);عمومی;15.0;10\n"
        "5;کالای تستی شماره پنج;ساده (واحد);عمومی;20.0;10\n"
        "2;کالای تستی شماره دو;ساده (واحد);عمومی;25.0;10\n"
        "1;کالای تستی شماره یک;ساده (واحد);عمومی;30.0;10\n"
    )

    with TestClient(app) as client:
        login_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        dev_cookie = login_res.cookies["store_admin_session"]

        import_res = client.post(
            "/admin/products/import-excel",
            files={"file": ("test_no_collision.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")},
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )
        assert import_res.status_code == 302

        # Verify all 5 products exist in products list
        list_res = client.get("/admin/products", cookies={"store_admin_session": dev_cookie})
        assert list_res.status_code == 200
        assert "کالای تستی شماره پنجاه" in list_res.text
        assert "کالای تستی شماره بیست" in list_res.text
        assert "کالای تستی شماره پنج" in list_res.text
        assert "کالای تستی شماره دو" in list_res.text
        assert "کالای تستی شماره یک" in list_res.text


def test_import_products_excel_downloads_external_images():
    """
    Verify that when product has an external HTTP/HTTPS image URL in CSV/Excel,
    it is automatically downloaded and saved to local /uploads/products/ storage.
    """
    import io
    from unittest.mock import patch, MagicMock
    from app.database import AsyncSessionLocal
    from app.models.product import Product
    import asyncio

    csv_content = (
        "کد محصول (ID);عنوان کالا;نوع محصول;دسته;قیمت پایه ($);موجودی انبار;آدرس تصویر\n"
        "888;کالای دانلود عکس;ساده (واحد);عمومی;12.0;5;https://cdn.example.com/p/special_cat.jpg\n"
    )

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b"\xff\xd8\xff\xe0\x00\x10JFIFfakeimagedata"

    with patch("httpx.AsyncClient.get", return_value=mock_resp):
        with TestClient(app) as client:
            login_res = client.post(
                "/admin/login",
                data={
                    "username": settings.WEB_ADMIN_USERNAME,
                    "password": settings.WEB_ADMIN_PASSWORD,
                },
                follow_redirects=False,
            )
            dev_cookie = login_res.cookies["store_admin_session"]

            import_res = client.post(
                "/admin/products/import-excel",
                files={"file": ("test_ext_image.csv", io.BytesIO(csv_content.encode("utf-8")), "text/csv")},
                cookies={"store_admin_session": dev_cookie},
                follow_redirects=False,
            )
            assert import_res.status_code == 302

    async def verify_db():
        for _ in range(25):
            async with AsyncSessionLocal() as session:
                prod = await session.get(Product, 888)
                if prod and prod.image_url and prod.image_url.startswith("/uploads/products/"):
                    break
            await asyncio.sleep(0.1)

        async with AsyncSessionLocal() as session:
            prod = await session.get(Product, 888)
            assert prod is not None
            assert prod.image_url is not None
            assert prod.image_url.startswith("/uploads/products/ext_")
            assert prod.image_url.endswith(".jpg")
            # Verify file exists on local filesystem
            fname = prod.image_url.split("/")[-1]
            fpath = settings.UPLOAD_DIR / "products" / fname
            assert fpath.exists()
            assert fpath.read_bytes() == mock_resp.content
            # Cleanup
            fpath.unlink(missing_ok=True)

    asyncio.run(verify_db())

