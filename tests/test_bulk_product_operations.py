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
