import pytest
from httpx import AsyncClient, ASGITransport
from main import app
from app.database import get_session_context
from app.models.shipping import ShippingMethod


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_webapp_bootstrap_shipping_methods_title_and_name():
    """Verify webapp bootstrap returns shipping methods with both 'title' and 'name' keys"""
    async with get_session_context() as session:
        # Ensure at least one shipping method exists
        sm = ShippingMethod(
            title="پیک فوری موتوری",
            cost_irr=60000,
            description="تحویل ۲ ساعته",
            is_active=True,
            sort_order=1,
        )
        session.add(sm)
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/webapp/bootstrap")
        assert resp.status_code == 200
        data = resp.json()
        assert "shipping_methods" in data
        methods = data["shipping_methods"]
        assert len(methods) > 0

        # Check keys
        method = next((m for m in methods if m["id"] == sm.id), methods[0])
        assert "title" in method
        assert "name" in method
        assert method["title"] == method["name"]
        assert method["title"] is not None
        assert method["name"] is not None
        assert "undefined" not in method["title"]
        assert "undefined" not in method["name"]


@pytest.mark.anyio
async def test_storefront_checkout_shipping_methods():
    """Verify storefront checkout loads without error and contains shipping methods"""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/checkout")
        assert resp.status_code == 200
        html = resp.text
        assert "انتخاب روش ارسال" in html
        assert "data-title=" in html
        assert "undefined" not in html
