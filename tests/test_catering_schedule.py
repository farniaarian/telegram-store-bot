import json
from app.models.product import Product
from app.models.order import Order, OrderItem, OrderStatus


def test_catering_product_multilingual_and_days():
    """Verify catering product multilingual fields and day availability checks"""
    prod = Product(
        title="باقالی‌پلو مجلسی با گوشت بره",
        title_ar="مجبوس باقلاء باللحم الإيراني الفاخر",
        title_en="Royal Persian Saffron Dill Rice with Slow-Cooked Lamb Shank",
        description="برنج زعفرانی با شوید و باقالی تازه و ماهیچه گوسفندی",
        description_ar="أرز بسمتي فاخر منقوع بالزعفران الإيراني والشبت مع لحم الخروف الطري",
        description_en="Tender slow-cooked lamb shank infused with blooming saffron and aromatic dill rice.",
        current_price_irr=4500,
        available_days=json.dumps(["saturday", "tuesday", "friday"]),
        is_active=True,
    )

    assert prod.title_ar == "مجبوس باقلاء باللحم الإيراني الفاخر"
    assert (
        prod.title_en == "Royal Persian Saffron Dill Rice with Slow-Cooked Lamb Shank"
    )
    assert prod.days_list == ["saturday", "tuesday", "friday"]

    # Check day availability
    assert prod.is_available_on_day("saturday") is True
    assert prod.is_available_on_day("tuesday") is True
    assert prod.is_available_on_day("friday") is True
    assert prod.is_available_on_day("sunday") is False
    assert prod.is_available_on_day("monday") is False


def test_catering_daily_classic_product():
    """Verify daily classic dishes that are available on all days"""
    salad = Product(
        title="سالاد شیرازی اصیل",
        title_ar="سلطة شيرازية كلاسيكية طازجة",
        title_en="Authentic Shirazi Salad",
        current_price_irr=800,
        available_days=json.dumps(["all"]),
        is_active=True,
    )
    assert salad.days_list == ["all"]
    assert salad.is_available_on_day("saturday") is True
    assert salad.is_available_on_day("wednesday") is True
    assert salad.is_available_on_day("friday") is True


def test_catering_order_and_items_scheduling():
    """Verify Order delivery shift and OrderItem day/date scheduling"""
    order = Order(
        order_number="ORD-TEST1234",
        user_id=1,
        total_amount_irr=5500,
        currency="OMR",
        payment_gateway_type="COD",
        status=OrderStatus.PENDING_APPROVAL.value,
        delivery_shift="DAILY_LUNCH_12_15",
    )
    assert order.delivery_shift == "DAILY_LUNCH_12_15"
    assert order.currency == "OMR"
    assert order.payment_gateway_type == "COD"

    item = OrderItem(
        order_id=1,
        product_id=1,
        product_title="باقالی‌پلو مجلسی با گوشت بره",
        quantity=2,
        unit_price_irr=4500,
        total_price_irr=9000,
        scheduled_day="saturday",
        scheduled_date="2026-11-07",
    )
    assert item.scheduled_day == "saturday"
    assert item.scheduled_date == "2026-11-07"
