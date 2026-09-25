import pytest
from unittest.mock import AsyncMock, MagicMock
from app.models.order import Order, OrderStatus, infer_delivery_type_from_title
from app.services.reporting import (
    ensure_supergroup_topics,
    send_supergroup_message_resilient,
    send_supergroup_photo_resilient,
)
from app.models.setting import AppSetting
from sqlalchemy.future import select


def test_infer_delivery_type():
    assert infer_delivery_type_from_title("پست پیشتاز سراسری") == "POST"
    assert infer_delivery_type_from_title("تیپاکس اکسپرس") == "POST"
    assert infer_delivery_type_from_title("پیک موتوری فوری تهران") == "COURIER"
    assert infer_delivery_type_from_title("اسنپ باکس شهری") == "COURIER"
    assert infer_delivery_type_from_title("تحویل حضوری در شعبه مرکزی") == "IN_PERSON"
    assert infer_delivery_type_from_title(None) == "POST"
    assert infer_delivery_type_from_title("") == "POST"


def test_order_resolved_delivery_type_property():
    # Order without explicit courier, with courier shipping title
    order = Order(
        order_number="ORD-101",
        delivery_type="POST",
        shipping_method_title="پیک ویژه پایتخت",
    )
    assert order.resolved_delivery_type == "COURIER"

    # Order with in-person title
    order2 = Order(
        order_number="ORD-102",
        delivery_type="POST",
        shipping_method_title="مراجعه و دریافت حضوری",
    )
    assert order2.resolved_delivery_type == "IN_PERSON"

    # Order with standard post
    order3 = Order(
        order_number="ORD-103",
        delivery_type="POST",
        shipping_method_title="پست ویژه سفارشی",
    )
    assert order3.resolved_delivery_type == "POST"

    # Explicit override to COURIER
    order4 = Order(
        order_number="ORD-104",
        delivery_type="COURIER",
        shipping_method_title="پست پیشتاز",
    )
    assert order4.resolved_delivery_type == "COURIER"


@pytest.mark.anyio
async def test_resilient_message_fallback_on_thread_error():
    bot = AsyncMock()

    # First call with message_thread_id raises Bad Request: message thread not found
    # Second call (without message_thread_id) succeeds
    sent_fallback = MagicMock()
    sent_fallback.message_id = 9999

    async def side_effect(**kwargs):
        if "message_thread_id" in kwargs:
            from aiogram.exceptions import TelegramBadRequest
            raise TelegramBadRequest(method=MagicMock(), message="Bad Request: message thread not found")
        return sent_fallback

    bot.send_message.side_effect = side_effect

    res = await send_supergroup_message_resilient(
        bot=bot,
        chat_id=-100123456789,
        text="Test alert",
        topic_id=250,
    )

    assert res == sent_fallback
    assert bot.send_message.call_count == 2
    # Verify fallback call did not have message_thread_id
    second_call_kwargs = bot.send_message.call_args_list[1].kwargs
    assert "message_thread_id" not in second_call_kwargs
    assert second_call_kwargs["chat_id"] == -100123456789
