import pytest
import zipfile
import gzip
import json
from starlette.testclient import TestClient

from main import app
from app.config import settings
from app.services.backup import (
    create_database_backup,
    create_full_system_backup,
    get_database_file_path,
)


@pytest.mark.anyio
async def test_database_backup_creation():
    db_file = get_database_file_path()
    assert db_file is not None

    backup_path = await create_database_backup()
    assert backup_path is not None
    assert backup_path.exists()
    assert backup_path.name.endswith(".sqlite.gz")
    assert backup_path.stat().st_size > 0

    # Verify gzip can decompress it
    with gzip.open(backup_path, "rb") as f:
        content = f.read(100)
        assert len(content) > 0


@pytest.mark.anyio
async def test_full_system_backup_creation():
    # Create sample media file in uploads if none exists
    test_media = settings.UPLOAD_DIR / "branding" / "test_brand_logo.png"
    test_media.parent.mkdir(parents=True, exist_ok=True)
    test_media.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRtest")

    zip_path = await create_full_system_backup()
    assert zip_path is not None
    assert zip_path.exists()
    assert zip_path.name.endswith(".zip")
    assert zip_path.stat().st_size > 0

    # Verify ZIP contents
    with zipfile.ZipFile(zip_path, "r") as zipf:
        namelist = zipf.namelist()
        assert "manifest.json" in namelist
        assert "database/store.db" in namelist
        assert ".env" in namelist or "config/.env" in namelist
        # Verify media file is archived
        has_media = any(name.startswith("uploads/") for name in namelist)
        assert has_media is True

        manifest_data = json.loads(zipf.read("manifest.json").decode("utf-8"))
        assert manifest_data["backup_type"] == "full_system"
        assert manifest_data["has_database"] is True
        assert manifest_data["has_env"] is True
        assert manifest_data["total_media_files"] > 0


def test_backup_download_endpoints():
    with TestClient(app) as client:
        # 1. Unauthenticated download should be rejected
        unauth_res = client.get(
            "/admin/backup/download?type=full", follow_redirects=False
        )
        assert unauth_res.status_code in (302, 307, 401, 403)

        # 2. Authenticated Admin download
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

        # Download DB backup
        db_res = client.get(
            "/admin/backup/download?type=db",
            cookies={"store_admin_session": dev_cookie},
        )
        assert db_res.status_code == 200
        assert "application/gzip" in db_res.headers.get("content-type", "")

        # Download Full Backup
        full_res = client.get(
            "/admin/backup/download?type=full",
            cookies={"store_admin_session": dev_cookie},
        )
        assert full_res.status_code == 200
        assert "application/zip" in full_res.headers.get("content-type", "")
