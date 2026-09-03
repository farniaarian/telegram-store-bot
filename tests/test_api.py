import unittest
from fastapi.testclient import TestClient
from main import app

class TestWebAdminAPI(unittest.TestCase):

    def test_routes_with_lifespan(self):
        with TestClient(app) as client:
            # 1. Test root redirect
            res = client.get("/", follow_redirects=False)
            self.assertEqual(res.status_code, 307)
            self.assertEqual(res.headers["location"], "/admin/dashboard")

            # 2. Test login page renders
            login_res = client.get("/admin/login")
            self.assertEqual(login_res.status_code, 200)
            self.assertIn("ورود به پنل مدیریت", login_res.text)

            # 3. Test wrong login
            wrong_res = client.post("/admin/login", data={"username": "wrong", "password": "wrong"})
            self.assertEqual(wrong_res.status_code, 400)
            self.assertIn("اشتباه است", wrong_res.text)

            # 4. Test valid login and dashboard access
            auth_res = client.post("/admin/login", data={"username": "admin", "password": "adminpassword123"}, follow_redirects=False)
            self.assertEqual(auth_res.status_code, 302)
            self.assertIn("store_admin_session", auth_res.cookies)

            cookie_val = auth_res.cookies["store_admin_session"]
            dash_res = client.get("/admin/dashboard", cookies={"store_admin_session": cookie_val})
            self.assertEqual(dash_res.status_code, 200)
            self.assertIn("داشبورد تحلیلی فروشگاه", dash_res.text)
            self.assertIn("نرخ جاری دلار / تتر", dash_res.text)

if __name__ == "__main__":
    unittest.main()
