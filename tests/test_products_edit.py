from fastapi.testclient import TestClient
from main import app
from app.config import settings
from app.models.admin_user import AdminRole


def test_product_edit_flow():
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

        # 2. Add a test product
        add_res = client.post(
            "/admin/products/add",
            data={
                "title": "غذای خشک تست اولیه",
                "brand": "برند تست",
                "tags": "تست1, تست2",
                "product_type": "simple",
                "base_price_usd": 10.0,
                "stock_quantity": 15,
                "low_stock_threshold": 3,
                "description": "توضیحات اولیه محصول برای تست",
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )
        assert add_res.status_code == 302

        # 3. Find created product from products list
        list_res = client.get(
            "/admin/products", cookies={"store_admin_session": dev_cookie}
        )
        assert list_res.status_code == 200
        assert "غذای خشک تست اولیه" in list_res.text

        import re

        match = re.search(r"openEditProductModal\((\d+)\)", list_res.text)
        assert match is not None
        prod_id = int(match.group(1))

        # 4. Test GET /admin/products/{id}/data
        data_res = client.get(
            f"/admin/products/{prod_id}/data",
            cookies={"store_admin_session": dev_cookie},
        )
        assert data_res.status_code == 200
        prod_data = data_res.json()
        assert prod_data["id"] == prod_id
        assert prod_data["title"] == "غذای خشک تست اولیه"
        assert prod_data["brand"] == "برند تست"
        assert prod_data["stock_quantity"] == 15
        assert prod_data["base_price_usd"] == 10.0

        # 5. Edit the product
        edit_res = client.post(
            f"/admin/products/{prod_id}/edit",
            data={
                "title": "غذای سگ رفلکس پلاس - ویرایش شده",
                "brand": "Reflex Plus",
                "tags": "تست_جدید, پرفروش, پریمیوم",
                "product_type": "simple",
                "base_price_usd": 25.0,
                "custom_margin_percent": 20.0,
                "custom_fixed_fee": 15000,
                "wholesale_price_usd": 20.0,
                "min_wholesale_quantity": 4,
                "stock_quantity": 45,
                "low_stock_threshold": 5,
                "description": "توضیحات محصول با موفقیت ویرایش شد",
                "is_active": "true",
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )
        assert edit_res.status_code == 302

        # 6. Verify changes via GET data endpoint
        data_res2 = client.get(
            f"/admin/products/{prod_id}/data",
            cookies={"store_admin_session": dev_cookie},
        )
        assert data_res2.status_code == 200
        updated = data_res2.json()
        assert updated["title"] == "غذای سگ رفلکس پلاس - ویرایش شده"
        assert updated["brand"] == "Reflex Plus"
        assert "تست_جدید" in updated["tags"]
        assert updated["stock_quantity"] == 45
        assert updated["low_stock_threshold"] == 5
        assert updated["base_price_usd"] == 25.0
        assert updated["custom_margin_percent"] == 20.0
        assert updated["custom_fixed_fee"] == 15000
        assert updated["wholesale_price_usd"] == 20.0
        assert updated["min_wholesale_quantity"] == 4
        assert updated["current_price_irr"] > 0
        assert updated["wholesale_price_irr"] > 0
        assert updated["description"] == "توضیحات محصول با موفقیت ویرایش شد"

        # 7. Test RBAC: Create an admin without 'products' permission (e.g. Accountant)
        acc_user = "acc_prod_edit_test"
        acc_pass = "AccTestPass123!"
        client.post(
            "/admin/admins/add",
            data={
                "username": acc_user,
                "password": acc_pass,
                "full_name": "تست حسابدار",
                "role": AdminRole.ACCOUNTANT,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )

        acc_login = client.post(
            "/admin/login",
            data={"username": acc_user, "password": acc_pass},
            follow_redirects=False,
        )
        acc_cookie = acc_login.cookies["store_admin_session"]

        # Attempt to edit as Accountant must return 403
        bad_edit = client.post(
            f"/admin/products/{prod_id}/edit",
            data={"title": "تلاش غیرمجاز برای تغییر نام"},
            cookies={"store_admin_session": acc_cookie},
            follow_redirects=False,
        )
        assert bad_edit.status_code == 403
