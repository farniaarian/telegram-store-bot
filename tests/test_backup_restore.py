import pytest
import gzip
import io
from fastapi.testclient import TestClient

from main import app
from app.config import settings
from app.services.backup import (
    create_database_backup,
    create_full_system_backup,
    restore_system_backup,
    get_database_file_path,
)


@pytest.mark.anyio
async def test_restore_database_from_gz():
    # 1. Create a gz backup
    backup_gz = await create_database_backup()
    assert backup_gz is not None
    assert backup_gz.exists()

    # 2. Perform restore
    result = await restore_system_backup(backup_gz, restore_env=False)
    assert result["success"] is True
    assert result["database_restored"] is True
    assert result["safety_backup"] is not None


@pytest.mark.anyio
async def test_restore_from_zip_archive():
    # 1. Place a test media file in uploads
    test_media = settings.UPLOAD_DIR / "products" / "test_prod_restore.jpg"
    test_media.parent.mkdir(parents=True, exist_ok=True)
    test_media.write_bytes(b"JPEG_TEST_CONTENT_12345")

    # 2. Create a full zip backup
    zip_backup = await create_full_system_backup()
    assert zip_backup is not None
    assert zip_backup.exists()

    # 3. Delete or alter test media to ensure restore puts it back
    if test_media.exists():
        test_media.unlink()
    assert not test_media.exists()

    # 4. Perform restore
    result = await restore_system_backup(zip_backup, restore_env=False)
    assert result["success"] is True
    assert result["database_restored"] is True
    assert result["media_files_restored"] > 0
    assert result["env_restored"] is False

    # Check that test media was restored
    assert test_media.exists()
    assert test_media.read_bytes() == b"JPEG_TEST_CONTENT_12345"


@pytest.mark.anyio
async def test_restore_invalid_corrupt_file(tmp_path):
    corrupt_file = tmp_path / "corrupt.zip"
    corrupt_file.write_bytes(b"NOT_A_ZIP_OR_SQLITE_FILE")

    with pytest.raises(ValueError):
        await restore_system_backup(corrupt_file)


def test_backup_restore_endpoint_flow():
    with TestClient(app) as client:
        # 1. Unauthorized request
        unauth_res = client.post(
            "/admin/backup/restore",
            files={"backup_file": ("test.zip", b"fake", "application/zip")},
            follow_redirects=False,
        )
        assert unauth_res.status_code in (302, 307, 401, 403)

        # 2. Login as admin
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

        # 3. Create a valid in-memory sqlite gzip file
        db_file = get_database_file_path()
        assert db_file is not None and db_file.exists()

        gz_buffer = io.BytesIO()
        with open(db_file, "rb") as f_in:
            with gzip.open(gz_buffer, "wb") as f_out:
                f_out.write(f_in.read())
        gz_buffer.seek(0)

        # 4. Upload and restore via endpoint
        restore_res = client.post(
            "/admin/backup/restore",
            files={
                "backup_file": (
                    "store_backup_test.sqlite.gz",
                    gz_buffer.getvalue(),
                    "application/gzip",
                )
            },
            data={"restore_env": "false"},
            cookies={"store_admin_session": dev_cookie},
        )
        assert restore_res.status_code == 200
        data = restore_res.json()
        assert data["success"] is True
        assert data["details"]["database_restored"] is True
