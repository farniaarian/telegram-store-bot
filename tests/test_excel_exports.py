import io
import pytest
import openpyxl
from fastapi.testclient import TestClient

from main import app
from app.config import settings
from app.models.admin_user import AdminRole

def test_excel_exports_suite():
    with TestClient(app) as client:
        # 1. Login as developer superadmin
        login_res = client.post(
            "/admin/login",
            data={"username": settings.WEB_ADMIN_USERNAME, "password": settings.WEB_ADMIN_PASSWORD},
            follow_redirects=False
        )
        assert login_res.status_code == 302
        dev_cookie = login_res.cookies["store_admin_session"]
        cookies = {"store_admin_session": dev_cookie}

        # ----------------------------------------------------
        # 2. Test Products Excel Export
        # ----------------------------------------------------
        prod_export_res = client.get("/admin/products/export", cookies=cookies)
        assert prod_export_res.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in prod_export_res.headers["content-type"]
        assert "attachment; filename=products_catalog_" in prod_export_res.headers["content-disposition"]
        assert len(prod_export_res.content) > 0

        # Validate openpyxl workbook
        wb_prods = openpyxl.load_workbook(io.BytesIO(prod_export_res.content))
        ws_prods = wb_prods.active
        assert ws_prods.title == "کاتالوگ و انبار محصولات"
        assert ws_prods.views.sheetView[0].rightToLeft is True
        # Check header cells
        headers_prods = [ws_prods.cell(row=1, column=col).value for col in range(1, ws_prods.max_column + 1)]
        assert "عنوان کالا" in headers_prods
        assert "کد محصول (ID)" in headers_prods
        assert "قیمت نهایی تک‌فروشی (تومان)" in headers_prods
        assert "موجودی انبار" in headers_prods
        assert "وضعیت در کانال" in headers_prods

        # 2.1 Test Customized Columns with 'cols' comma-separated string
        custom_cols_res = client.get(
            "/admin/products/export?cols=id,title,stock_quantity",
            cookies=cookies,
        )
        assert custom_cols_res.status_code == 200
        wb_custom = openpyxl.load_workbook(io.BytesIO(custom_cols_res.content))
        ws_custom = wb_custom.active
        custom_headers = [
            ws_custom.cell(row=1, column=col).value
            for col in range(1, ws_custom.max_column + 1)
        ]
        assert custom_headers == ["کد محصول (ID)", "عنوان کالا", "موجودی انبار"]

        # 2.2 Test Customized Columns with repeated 'columns' query parameter
        custom_cols_res2 = client.get(
            "/admin/products/export?columns=id&columns=title&columns=current_price_irr",
            cookies=cookies,
        )
        assert custom_cols_res2.status_code == 200
        wb_custom2 = openpyxl.load_workbook(io.BytesIO(custom_cols_res2.content))
        ws_custom2 = wb_custom2.active
        custom_headers2 = [
            ws_custom2.cell(row=1, column=col).value
            for col in range(1, ws_custom2.max_column + 1)
        ]
        assert custom_headers2 == [
            "کد محصول (ID)",
            "عنوان کالا",
            "قیمت نهایی تک‌فروشی (تومان)",
        ]

        # ----------------------------------------------------
        # 3. Test Orders Excel Export
        # ----------------------------------------------------
        orders_export_res = client.get("/admin/orders/export", cookies=cookies)
        assert orders_export_res.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in orders_export_res.headers["content-type"]
        assert "attachment; filename=orders_report_" in orders_export_res.headers["content-disposition"]
        assert len(orders_export_res.content) > 0

        wb_orders = openpyxl.load_workbook(io.BytesIO(orders_export_res.content))
        ws_orders = wb_orders.active
        assert ws_orders.title == "گزارش جامع سفارشات"
        assert ws_orders.views.sheetView[0].rightToLeft is True
        headers_orders = [ws_orders.cell(row=1, column=col).value for col in range(1, ws_orders.max_column + 1)]
        assert "شماره سفارش" in headers_orders
        assert "وضعیت سفارش" in headers_orders
        assert "مبلغ نهایی فاکتور (تومان)" in headers_orders
        assert "کد رهگیری / مشخصات ارسال" in headers_orders

        # Filtered orders export
        orders_filtered_res = client.get("/admin/orders/export?status=APPROVED", cookies=cookies)
        assert orders_filtered_res.status_code == 200
        assert "attachment; filename=orders_report_approved_" in orders_filtered_res.headers["content-disposition"]

        # ----------------------------------------------------
        # 4. Test Users / Customers Excel Export
        # ----------------------------------------------------
        users_export_res = client.get("/admin/users/export", cookies=cookies)
        assert users_export_res.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in users_export_res.headers["content-type"]
        assert "attachment; filename=users_report_" in users_export_res.headers["content-disposition"]
        assert len(users_export_res.content) > 0

        wb_users = openpyxl.load_workbook(io.BytesIO(users_export_res.content))
        ws_users = wb_users.active
        assert ws_users.title == "لیست مشتریان و اعضا"
        assert ws_users.views.sheetView[0].rightToLeft is True
        headers_users = [ws_users.cell(row=1, column=col).value for col in range(1, ws_users.max_column + 1)]
        assert "شناسه عددی تلگرام" in headers_users
        assert "موجودی کیف پول (تومان)" in headers_users
        assert "تعداد کل سفارشات" in headers_users
        assert "مجموع خرید موفق (تومان)" in headers_users

        # Filtered users export
        users_filtered_res = client.get("/admin/users/export?role=RETAIL&has_wallet=1", cookies=cookies)
        assert users_filtered_res.status_code == 200

        # ----------------------------------------------------
        # 5. Test Payment Cards Excel Export
        # ----------------------------------------------------
        cards_export_res = client.get("/admin/cards/export", cookies=cookies)
        assert cards_export_res.status_code == 200
        assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in cards_export_res.headers["content-type"]
        assert "attachment; filename=payment_cards_" in cards_export_res.headers["content-disposition"]
        assert len(cards_export_res.content) > 0

        wb_cards = openpyxl.load_workbook(io.BytesIO(cards_export_res.content))
        ws_cards = wb_cards.active
        assert ws_cards.title == "حساب‌ها و روش‌های پرداخت"
        assert ws_cards.views.sheetView[0].rightToLeft is True
        headers_cards = [ws_cards.cell(row=1, column=col).value for col in range(1, ws_cards.max_column + 1)]
        assert "شماره کارت / آدرس حساب" in headers_cards
        assert "نام بانک / شبکه" in headers_cards
        assert "آیدی تلگرام مسئول حساب" in headers_cards

        # Filtered cards export
        cards_filtered_res = client.get("/admin/cards/export?category=IRANIAN_CARD", cookies=cookies)
        assert cards_filtered_res.status_code == 200
        assert "attachment; filename=payment_cards_iranian_card_" in cards_filtered_res.headers["content-disposition"]

        # ----------------------------------------------------
        # 6. Unauthenticated Access Protection
        # ----------------------------------------------------
        client.cookies.clear()
        unauth_p = client.get("/admin/products/export", follow_redirects=False)
        assert unauth_p.status_code in [302, 307, 401, 403]

        unauth_o = client.get("/admin/orders/export", follow_redirects=False)
        assert unauth_o.status_code in [302, 307, 401, 403]

        unauth_u = client.get("/admin/users/export", follow_redirects=False)
        assert unauth_u.status_code in [302, 307, 401, 403]

        unauth_c = client.get("/admin/cards/export", follow_redirects=False)
        assert unauth_c.status_code in [302, 307, 401, 403]


def test_excel_exports_rbac_permissions():
    """Verify that admin users without required permissions are rejected (403)"""
    with TestClient(app) as client:
        # 1. Login as developer
        client.post(
            "/admin/login",
            data={"username": settings.WEB_ADMIN_USERNAME, "password": settings.WEB_ADMIN_PASSWORD},
            follow_redirects=False
        )

        # 2. Create an accountant sub-admin (only has finance/orders and cards permissions)
        create_acc = client.post(
            "/admin/admins/add",
            data={
                "username": "excel_accountant_test",
                "full_name": "حسابدار مالی تست",
                "password": "pass_accountant_123",
                "role": AdminRole.ACCOUNTANT
            },
            follow_redirects=False
        )
        assert create_acc.status_code in [302, 200]

        # 3. Create a fulfillment sub-admin (only has shipping/orders edit)
        create_disp = client.post(
            "/admin/admins/add",
            data={
                "username": "excel_dispatcher_test",
                "full_name": "مسئول انبار و ارسال تست",
                "password": "pass_dispatcher_123",
                "role": AdminRole.FULFILLMENT
            },
            follow_redirects=False
        )
        assert create_disp.status_code in [302, 200]

        # Login as accountant
        acc_login = client.post(
            "/admin/login",
            data={"username": "excel_accountant_test", "password": "pass_accountant_123"},
            follow_redirects=False
        )
        acc_cookie = {"store_admin_session": acc_login.cookies["store_admin_session"]}

        # Accountant CAN export orders and cards
        assert client.get("/admin/orders/export", cookies=acc_cookie).status_code == 200
        assert client.get("/admin/cards/export", cookies=acc_cookie).status_code == 200

        # Accountant CANNOT export products (lacks products permission)
        prod_res = client.get("/admin/products/export", cookies=acc_cookie)
        assert prod_res.status_code == 403

        # Accountant CANNOT export users (lacks users permission)
        user_res = client.get("/admin/users/export", cookies=acc_cookie)
        assert user_res.status_code == 403

        # Login as dispatcher
        disp_login = client.post(
            "/admin/login",
            data={"username": "excel_dispatcher_test", "password": "pass_dispatcher_123"},
            follow_redirects=False
        )
        disp_cookie = {"store_admin_session": disp_login.cookies["store_admin_session"]}

        # Dispatcher has orders_edit_shipping but not full orders, users, products, or cards
        disp_cards = client.get("/admin/cards/export", cookies=disp_cookie)
        assert disp_cards.status_code == 403

        disp_users = client.get("/admin/users/export", cookies=disp_cookie)
        assert disp_users.status_code == 403



def test_import_semicolon_delimited_csv_with_persian_and_long_fields():
    with TestClient(app) as client:
        login_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        cookies = {"store_admin_session": login_res.cookies["store_admin_session"]}

        csv_content = (
            "کد محصول (ID);عنوان کالا;نوع محصول;شناسه والد;دسته;برند;برچسب;تصویر شاخص;آدرس تصویر;توضیحات;تاریخ ثبت;قیمت نهایی تک;قیمت ثابت (تومان);قیمت پایه ($);سود اختصاصی (٪);کارمزد ثابت (تومان);قیمت عمده (تومان);قیمت عمده ($);حداقل تعداد عمده;موجودی انبار;آستانه هشدار کسری;وضعیت فروشگاه;وضعیت در کانال;شناسه ووکامرس\n"
            "99981;دستمال مرطوب سمی‌کولن تستی;ساده (واحد);—;بهداشتی > دستمال;برند تستی;برچسب_تست;;/uploads/products/wc_test_img.jpg;توضیحات بسیار طولانی محصول تستی;2026/09/25 16:34;260000;260000;2,65;سراسری;سراسری;208000;0.85;1;50;3;فعال;ارسال نشده;99981\n"
        ).encode("utf-8")

        res = client.post(
            "/admin/products/import-excel",
            files={"file": ("test_semicolon.csv", io.BytesIO(csv_content), "text/csv")},
            cookies=cookies,
            follow_redirects=False,
        )
        assert res.status_code == 302

        # Verify product created
        async def _verify_imported():
            from sqlalchemy import select
            from app.database import AsyncSessionLocal
            from app.models.product import Product

            async with AsyncSessionLocal() as session:
                res = await session.execute(
                    select(Product).where(Product.title == "دستمال مرطوب سمی‌کولن تستی")
                )
                prod = res.scalars().first()
                assert prod is not None
                assert prod.brand == "برند تستی"
                assert prod.current_price_irr == 260000
                assert abs(prod.base_price_usd - 2.65) < 0.01
                assert prod.image_url == "/uploads/products/wc_test_img.jpg"
                assert prod.wc_product_id == 99981
                assert prod.is_active is True

                await session.delete(prod)
                await session.commit()

        import asyncio
        asyncio.run(_verify_imported())
