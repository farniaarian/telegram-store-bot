import unittest
from unittest.mock import patch
from fastapi import HTTPException
from starlette.testclient import TestClient

from main import app

try:
    from app.web.routes.bank_sms import verify_sms_webhook_token
except ImportError:
    verify_sms_webhook_token = None
from app.web.auth import hash_password, verify_password


class TestAuditRemediation(unittest.IsolatedAsyncioTestCase):
    def test_bank_sms_constant_time_verification(self):
        if verify_sms_webhook_token is None:
            self.skipTest("bank_sms route not present in this branch")

        class DummyRequest:
            def __init__(self, headers=None, client_host="127.0.0.1"):
                self.headers = headers or {}
                self.client = type("Client", (), {"host": client_host})()

        with patch("app.web.routes.bank_sms.settings") as mock_settings:
            mock_settings.BANK_SMS_WEBHOOK_SECRET = "super_secret_token_123"

            # 1. Valid via Header
            req = DummyRequest()
            res = verify_sms_webhook_token(
                req, x_sms_secret="super_secret_token_123", secret_query=None
            )
            self.assertTrue(res)

            # 2. Valid via Query
            res = verify_sms_webhook_token(
                req, x_sms_secret=None, secret_query="super_secret_token_123"
            )
            self.assertTrue(res)

            # 3. Valid via Bearer Auth
            req_bearer = DummyRequest(
                headers={"Authorization": "Bearer super_secret_token_123"}
            )
            res = verify_sms_webhook_token(
                req_bearer, x_sms_secret=None, secret_query=None
            )
            self.assertTrue(res)

            # 4. Invalid secret
            with self.assertRaises(HTTPException) as ctx:
                verify_sms_webhook_token(
                    req, x_sms_secret="wrong_token", secret_query=None
                )
            self.assertEqual(ctx.exception.status_code, 401)

            # 5. Missing secret when configured
            with self.assertRaises(HTTPException) as ctx:
                verify_sms_webhook_token(req, x_sms_secret=None, secret_query=None)
            self.assertEqual(ctx.exception.status_code, 401)

    def test_password_hashing_and_verification(self):
        plain = "MySecurePass123!@#"
        hashed = hash_password(plain)
        self.assertIsNotNone(hashed)
        self.assertNotEqual(hashed, plain)
        self.assertIn("$", hashed)

        # Verification succeeds with correct password
        self.assertTrue(verify_password(plain, hashed))
        # Verification fails with wrong password
        self.assertFalse(verify_password("WrongPassword!", hashed))

    def test_security_headers_standard_route(self):
        client = TestClient(app)
        res = client.get("/")
        headers = res.headers
        self.assertEqual(headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("x-xss-protection"), "1; mode=block")
        self.assertEqual(
            headers.get("referrer-policy"), "strict-origin-when-cross-origin"
        )
        self.assertIn("geolocation=(self)", headers.get("permissions-policy", ""))

    def test_security_headers_https_and_webapp(self):
        client = TestClient(app)

        # Test HSTS header on HTTPS
        res_https = client.get("/", headers={"x-forwarded-proto": "https"})
        self.assertEqual(
            res_https.headers.get("strict-transport-security"),
            "max-age=31536000; includeSubDomains",
        )

        # Test Telegram Mini App frame-ancestors
        res_webapp = client.get("/webapp")
        self.assertIn(
            "frame-ancestors 'self' https://web.telegram.org",
            res_webapp.headers.get("content-security-policy", ""),
        )
        self.assertNotIn("x-frame-options", res_webapp.headers)

    async def test_database_backup_service(self):
        from app.services.backup import create_database_backup

        with patch("app.services.backup.settings") as mock_settings:
            import tempfile
            from pathlib import Path

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = Path(tmpdir) / "test.db"
                db_path.write_bytes(b"SQLite format 3\x00")
                mock_settings.DATABASE_URL = f"sqlite+aiosqlite:///{db_path}"
                mock_settings.DATA_DIR = Path(tmpdir)

                backup_file = await create_database_backup()
                self.assertIsNotNone(backup_file)
                self.assertTrue(backup_file.exists())
                self.assertTrue(backup_file.name.endswith(".sqlite.gz"))
