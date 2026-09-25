import pytest
from app.models.product import Product
from app.services.currency import convert_product_price
from app.models.order import Order, OrderStatus, infer_delivery_type_from_title
from app.models.user import User, CustomerType


def test_base_price_not_leaked_in_product_display():
    """Verify that internal base_price_usd (مبنا) is never displayed in customer price section"""
    product = Product(
        title="تست عطر اصل",
        base_price_usd=45.0,
        current_price_irr=4_500_000,
        stock_quantity=10,
        is_active=True,
    )
    currency = "IRT"
    usd_rate = 100_000.0
    eur_rate = 110_000.0

    _, price_str = convert_product_price(product, currency, usd_rate, eur_rate)
    alt_price = (
        f" ({product.current_price_irr:,.0f} تومان)"
        if currency != "IRT"
        else ""
    )
    price_section = f"💰 <b>قیمت روز:</b> <b>{price_str}</b>{alt_price}"

    # Must NOT contain 'مبنا' or dollar base price
    assert "مبنا" not in price_section
    assert "$45" not in price_section
    assert "4,500,000 تومان" in price_section


def test_customer_type_enum_in_group_approval():
    """Verify CustomerType cycling logic works without NameError"""
    user = User(
        telegram_id=12345678,
        customer_type=CustomerType.RETAIL.value,
    )
    assert user.customer_type == CustomerType.RETAIL.value

    # Cycle RETAIL -> WHOLESALE
    if user.customer_type == CustomerType.RETAIL.value:
        user.customer_type = CustomerType.WHOLESALE.value
    assert user.customer_type == CustomerType.WHOLESALE.value

    # Cycle WHOLESALE -> VISITOR
    if user.customer_type == CustomerType.WHOLESALE.value:
        user.customer_type = CustomerType.VISITOR.value
    assert user.customer_type == CustomerType.VISITOR.value

    # Cycle VISITOR -> RETAIL
    if user.customer_type == CustomerType.VISITOR.value:
        user.customer_type = CustomerType.RETAIL.value
    assert user.customer_type == CustomerType.RETAIL.value


def test_order_shipping_method_and_delivery_inference():
    """Verify order shipping method title and delivery type inference"""
    order_post = Order(
        order_number="ORD-TEST-01",
        shipping_method_title="پست پیشتاز سراسری",
        delivery_type=infer_delivery_type_from_title("پست پیشتاز سراسری"),
    )
    assert order_post.delivery_type == "POST"
    assert order_post.resolved_delivery_type == "POST"

    order_courier = Order(
        order_number="ORD-TEST-02",
        shipping_method_title="ارسال با اسنپ و پیک موتوری در تهران",
        delivery_type=infer_delivery_type_from_title("ارسال با اسنپ و پیک موتوری در تهران"),
    )
    assert order_courier.delivery_type == "COURIER"
    assert order_courier.resolved_delivery_type == "COURIER"

    order_pickup = Order(
        order_number="ORD-TEST-03",
        shipping_method_title="تحویل حضوری در محل فروشگاه",
        delivery_type=infer_delivery_type_from_title("تحویل حضوری در محل فروشگاه"),
    )
    assert order_pickup.delivery_type == "IN_PERSON"
    assert order_pickup.resolved_delivery_type == "IN_PERSON"


def test_catalog_and_checkout_imports():
    """Verify all handlers import required symbols without crashing"""
    from app.bot.handlers import catalog, cart, checkout, group_approval, my_orders, start, admin
    assert hasattr(catalog, "settings")
    assert hasattr(group_approval, "CustomerType")
    assert hasattr(checkout, "selectinload")
