from aiogram.fsm.state import State, StatesGroup


class CheckoutStates(StatesGroup):
    waiting_for_name = State()
    waiting_for_phone = State()
    waiting_for_address = State()
    waiting_for_postal_code = State()
    waiting_for_shipping_method = State()
    waiting_for_location = State()  # ویژه دریافت موقعیت مکانی در صورت انتخاب پیک
    waiting_for_coupon_code = State()
    waiting_for_payment_gateway = State()
    waiting_for_receipt_photo = State()


class CatalogSearchStates(StatesGroup):
    waiting_for_keyword = State()


class AdminStates(StatesGroup):
    waiting_for_reject_reason = State()
    waiting_for_broadcast_message = State()
    waiting_for_new_stock = State()
