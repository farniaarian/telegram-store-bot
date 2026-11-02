from app.models.order import Order, infer_delivery_type_from_title
from app.bot.states import CheckoutStates
from app.web.routes.storefront import StoreOrderRequest, StoreCartItem
from app.web.routes.webapp import WebAppOrderCreateRequest, WebAppCartItem


def test_infer_delivery_type_from_title():
    assert infer_delivery_type_from_title("ارسال با پیک موتوری تهران") == "COURIER"
    assert infer_delivery_type_from_title("اسنپ باکس فوری") == "COURIER"
    assert infer_delivery_type_from_title("الوپیک ساعتی") == "COURIER"
    assert infer_delivery_type_from_title("تپسی اکسپرس") == "COURIER"
    assert infer_delivery_type_from_title("City Courier Express") == "COURIER"
    assert infer_delivery_type_from_title("تحویل حضوری در فروشگاه") == "IN_PERSON"
    assert infer_delivery_type_from_title("پست پیشتاز سراسری") == "POST"
    assert infer_delivery_type_from_title("تیپاکس") == "POST"
    assert infer_delivery_type_from_title(None) == "POST"


def test_order_model_location_fields():
    order = Order(
        order_number="ORD-TEST-1234",
        shipping_full_name="علی محمدی",
        shipping_phone="09121234567",
        shipping_address="تهران، خیابان ولیعصر، پلاک ۱",
        delivery_type="COURIER",
        shipping_latitude=35.7123,
        shipping_longitude=51.4012,
        shipping_location_url="https://www.google.com/maps?q=35.7123,51.4012",
    )
    assert order.shipping_latitude == 35.7123
    assert order.shipping_longitude == 51.4012
    assert "35.7123" in order.shipping_location_url
    assert order.resolved_delivery_type == "COURIER"


def test_order_table_columns_include_location():
    cols = [c.name for c in Order.__table__.columns]
    assert "shipping_latitude" in cols
    assert "shipping_longitude" in cols
    assert "shipping_location_url" in cols


def test_checkout_states_has_waiting_for_location():
    assert hasattr(CheckoutStates, "waiting_for_location")


def test_store_order_request_schema():
    req = StoreOrderRequest(
        customer_name="سارا حسینی",
        phone="09129876543",
        address="تهران، سعادت آباد، میدان کاج",
        latitude=35.7891,
        longitude=51.3762,
        location_url="https://neshan.org/maps/...",
        items=[StoreCartItem(product_id=1, quantity=2)],
    )
    assert req.latitude == 35.7891
    assert req.longitude == 51.3762
    assert req.location_url == "https://neshan.org/maps/..."


def test_webapp_order_request_schema():
    req = WebAppOrderCreateRequest(
        customer_name="رضا رضایی",
        phone="09351234567",
        address="تهران، صادقیه، فلکه دوم",
        latitude=35.7200,
        longitude=51.3300,
        location_url="https://balad.ir/...",
        items=[WebAppCartItem(product_id=2, quantity=1)],
    )
    assert req.latitude == 35.7200
    assert req.longitude == 51.3300
    assert req.location_url == "https://balad.ir/..."


def test_bot_product_detail_keyboard_points_to_miniapp():
    from app.bot.keyboards.inline import get_product_detail_keyboard
    from app.models.product import Product

    prod = Product(
        id=99,
        title="کالای آزمایشی",
        stock_quantity=10,
        current_price_irr=150000,
        is_active=True,
    )
    kb = get_product_detail_keyboard(prod)
    all_buttons = [btn for row in kb.inline_keyboard for btn in row]
    
    # Check that a button linking to Mini-App product page exists
    tma_prod_btn = next((b for b in all_buttons if "?prod=99" in (getattr(b.web_app, "url", "") or b.url or "")), None)
    assert tma_prod_btn is not None
    assert "مینی‌اپ" in tma_prod_btn.text or "Mini App" in tma_prod_btn.text


def test_bot_reply_keyboard_focused_on_support_and_auth():
    from app.bot.keyboards.reply import get_main_reply_keyboard

    kb = get_main_reply_keyboard()
    button_texts = [btn.text for row in kb.keyboard for btn in row]

    # Verify primary TMA button is present
    assert any("Mini App" in t for t in button_texts)
    # Verify support and auth buttons are present
    assert any("پشتیبانی" in t or "Support" in t for t in button_texts)
    assert any("احراز هویت" in t or "Login" in t for t in button_texts)
    assert any("پیگیری سفارش" in t or "Track Orders" in t for t in button_texts)

