from typing import AsyncGenerator
from contextlib import asynccontextmanager
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

from sqlalchemy import event

# Create async engine
# sqlite requires check_same_thread=False
connect_args = {}
if "sqlite" in settings.DATABASE_URL:
    connect_args["check_same_thread"] = False
    connect_args["timeout"] = 60.0

engine = create_async_engine(
    settings.DATABASE_URL, echo=False, connect_args=connect_args, future=True
)

if "sqlite" in settings.DATABASE_URL:

    @event.listens_for(engine.sync_engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=60000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


_db_initialized = False


async def ensure_db_ready():
    global _db_initialized
    if not _db_initialized:
        try:
            await init_db()
            _db_initialized = True
        except Exception as e:
            import logging

            logging.getLogger("store_bot.database").warning(
                f"ensure_db_ready encountered error: {e}"
            )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Dependency for FastAPI routes"""
    global _db_initialized
    if not _db_initialized:
        await ensure_db_ready()
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


@asynccontextmanager
async def get_session_context() -> AsyncGenerator[AsyncSession, None]:
    """Context manager for standalone jobs, bot handlers, and services"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db():
    """Create tables on startup and seed initial defaults"""
    global _db_initialized
    _db_initialized = True
    # Import all models to register with Base
    from app.models.shipping import ShippingMethod
    from sqlalchemy.future import select

    def _run_migrations(connection):
        from sqlalchemy import inspect, text

        inspector = inspect(connection)
        existing_tables = inspector.get_table_names()

        migrations = {
            "products": [
                ("brand", "VARCHAR(128)"),
                ("tags", "VARCHAR(255)"),
                ("product_type", "VARCHAR(32) DEFAULT 'simple'"),
                ("attributes_definition", "TEXT"),
                ("custom_margin_percent", "FLOAT"),
                ("custom_fixed_fee", "BIGINT"),
                ("wholesale_price_usd", "FLOAT"),
                ("wholesale_price_irr", "BIGINT"),
                ("min_wholesale_quantity", "INTEGER DEFAULT 1"),
                ("wc_product_id", "INTEGER"),
                ("wc_sku", "VARCHAR(64)"),
                ("wc_sync_at", "DATETIME"),
                ("base_price_usd", "FLOAT"),
                ("fixed_price_irr", "BIGINT"),
                ("current_price_irr", "BIGINT DEFAULT 0"),
                ("stock_quantity", "INTEGER DEFAULT 0"),
                ("low_stock_threshold", "INTEGER DEFAULT 3"),
                ("image_url", "VARCHAR(500)"),
                ("is_active", "BOOLEAN DEFAULT 1"),
                ("is_channel_posted", "BOOLEAN DEFAULT 0"),
                ("channel_posted_at", "DATETIME"),
                ("channel_message_id", "BIGINT"),
                ("is_catalog", "BOOLEAN DEFAULT 0"),
                ("visitor_price_usd", "FLOAT"),
                ("visitor_price_irr", "BIGINT"),
                ("compare_at_price_irr", "BIGINT"),
                ("special_sale_until", "DATETIME"),
                ("sale_starts_at", "DATETIME"),
                ("available_days", "TEXT"),
                ("title_ar", "VARCHAR(255)"),
                ("title_en", "VARCHAR(255)"),
                ("description_ar", "TEXT"),
                ("description_en", "TEXT"),
                ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
                ("updated_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
            ],
            "coupons": [
                ("id", "INTEGER PRIMARY KEY"),
                ("code", "VARCHAR(32) NOT NULL UNIQUE"),
                ("discount_type", "VARCHAR(16) DEFAULT 'PERCENTAGE'"),
                ("discount_value", "FLOAT NOT NULL"),
                ("max_discount_irr", "BIGINT"),
                ("min_order_irr", "BIGINT"),
                ("usage_limit", "INTEGER"),
                ("used_count", "INTEGER DEFAULT 0"),
                ("valid_from", "DATETIME"),
                ("valid_until", "DATETIME"),
                ("is_active", "BOOLEAN DEFAULT 1"),
                ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
                ("updated_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
            ],
            "reviews": [
                ("id", "INTEGER PRIMARY KEY"),
                ("user_id", "INTEGER NOT NULL"),
                ("product_id", "INTEGER NOT NULL"),
                ("rating", "INTEGER DEFAULT 5"),
                ("comment", "TEXT"),
                ("is_approved", "BOOLEAN DEFAULT 0"),
                ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
            ],
            "tickets": [
                ("id", "INTEGER PRIMARY KEY"),
                ("user_id", "INTEGER NOT NULL"),
                ("subject", "VARCHAR(255) NOT NULL"),
                ("status", "VARCHAR(32) DEFAULT 'OPEN'"),
                ("priority", "VARCHAR(32) DEFAULT 'MEDIUM'"),
                ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
                ("updated_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
            ],
            "ticket_messages": [
                ("id", "INTEGER PRIMARY KEY"),
                ("ticket_id", "INTEGER NOT NULL"),
                ("sender_type", "VARCHAR(32) NOT NULL"),
                ("sender_admin_name", "VARCHAR(128)"),
                ("message", "TEXT NOT NULL"),
                ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
            ],
            "users": [
                ("wallet_balance_irr", "BIGINT DEFAULT 0"),
                ("loyalty_points", "INTEGER DEFAULT 0"),
                ("customer_type", "VARCHAR(32) DEFAULT 'RETAIL'"),
                ("user_source", "VARCHAR(32) DEFAULT 'TELEGRAM'"),
                ("referral_code", "VARCHAR(32)"),
                ("referrer_id", "INTEGER"),
                ("preferred_currency", "VARCHAR(8) DEFAULT 'IRT'"),
                ("is_blocked", "BOOLEAN DEFAULT 0"),
                ("address", "VARCHAR(500)"),
                ("postal_code", "VARCHAR(32)"),
            ],
            "orders": [
                ("total_amount_irr", "BIGINT DEFAULT 0"),
                ("items_total_irr", "BIGINT DEFAULT 0"),
                ("shipping_cost_irr", "BIGINT DEFAULT 0"),
                ("shipping_method_id", "INTEGER"),
                ("shipping_method_title", "VARCHAR(128)"),
                ("wallet_paid_amount_irr", "BIGINT DEFAULT 0"),
                ("coupon_id", "INTEGER"),
                ("coupon_code", "VARCHAR(64)"),
                ("discount_amount_irr", "BIGINT DEFAULT 0"),
                ("is_wholesale", "BOOLEAN DEFAULT 0"),
                ("is_inventory_deducted", "BOOLEAN DEFAULT 0"),
                ("currency", "VARCHAR(8) DEFAULT 'IRT'"),
                ("payment_gateway_type", "VARCHAR(32) DEFAULT 'IRANIAN_CARD'"),
                ("payment_account_identifier", "VARCHAR(255)"),
                ("total_amount_currency", "FLOAT DEFAULT 0.0"),
                ("tracking_code", "VARCHAR(128)"),
                ("shipping_full_name", "VARCHAR(128)"),
                ("shipping_phone", "VARCHAR(32)"),
                ("shipping_address", "TEXT"),
                ("shipping_postal_code", "VARCHAR(32)"),
                ("shipping_latitude", "FLOAT"),
                ("shipping_longitude", "FLOAT"),
                ("shipping_location_url", "VARCHAR(500)"),
                ("customer_notes", "TEXT"),
                ("delivery_type", "VARCHAR(32) DEFAULT 'POST'"),
                ("courier_phone", "VARCHAR(64)"),
                ("courier_name", "VARCHAR(128)"),
                ("pickup_address", "TEXT"),
                ("pickup_hours", "VARCHAR(128)"),
                ("shipping_note", "TEXT"),
                ("wc_order_id", "INTEGER"),
                ("crypto_txid", "VARCHAR(255)"),
                ("crypto_amount", "FLOAT DEFAULT 0.0"),
                ("payment_delta_irr", "BIGINT DEFAULT 0"),
                ("delivery_shift", "VARCHAR(64) DEFAULT 'DAILY_LUNCH_12_15'"),
            ],
            "order_items": [
                ("scheduled_day", "VARCHAR(32)"),
                ("scheduled_date", "VARCHAR(32)"),
            ],
            "product_variations": [
                ("wholesale_price_usd", "FLOAT"),
                ("wholesale_price_irr", "BIGINT"),
                ("visitor_price_usd", "FLOAT"),
                ("visitor_price_irr", "BIGINT"),
                ("min_wholesale_quantity", "INTEGER DEFAULT 1"),
                ("custom_margin_percent", "FLOAT"),
                ("custom_fixed_fee", "BIGINT"),
                ("wc_variation_id", "INTEGER"),
                ("sku", "VARCHAR(64)"),
                ("attributes_json", "TEXT"),
                ("base_price_usd", "FLOAT"),
                ("fixed_price_irr", "BIGINT"),
                ("current_price_irr", "BIGINT DEFAULT 0"),
                ("stock_quantity", "INTEGER DEFAULT 0"),
                ("is_active", "BOOLEAN DEFAULT 1"),
            ],
            "bank_cards": [
                ("gateway_type", "VARCHAR(32) DEFAULT 'IRANIAN_CARD'"),
                ("currency", "VARCHAR(8) DEFAULT 'IRT'"),
                ("instructions", "TEXT"),
                ("usage_count", "INTEGER DEFAULT 0"),
                ("last_used_at", "DATETIME"),
                ("assigned_telegram_user", "VARCHAR(128)"),
            ],
        }

        for table_name, columns in migrations.items():
            if table_name in existing_tables:
                existing_cols = {
                    col["name"] for col in inspector.get_columns(table_name)
                }
                for col_name, col_type in columns:
                    if col_name not in existing_cols:
                        try:
                            connection.execute(
                                text(
                                    f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"
                                )
                            )
                        except Exception:
                            pass

        # Sanitize any NULLs in users table to prevent NoneType comparisons and template crashes
        if "users" in existing_tables:
            try:
                connection.execute(
                    text(
                        "UPDATE users SET wallet_balance_irr = 0 WHERE wallet_balance_irr IS NULL"
                    )
                )
                connection.execute(
                    text(
                        "UPDATE users SET customer_type = 'RETAIL' WHERE customer_type IS NULL"
                    )
                )
                connection.execute(
                    text(
                        "UPDATE users SET preferred_currency = 'IRT' WHERE preferred_currency IS NULL"
                    )
                )
                connection.execute(
                    text("UPDATE users SET is_blocked = 0 WHERE is_blocked IS NULL")
                )
            except Exception:
                pass

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_run_migrations)

    # Seed default shipping methods if table is empty
    async with get_session_context() as session:
        res = await session.execute(select(ShippingMethod))
        existing = res.scalars().first()
        if not existing:
            default_methods = [
                ShippingMethod(
                    title="پیک موتوری (ویژه تهران)",
                    cost_irr=60000,
                    description="تحویل در همان روز کاری برای شهر تهران",
                    is_active=True,
                    sort_order=1,
                ),
                ShippingMethod(
                    title="پست پیشتاز (سراسر کشور)",
                    cost_irr=40000,
                    description="تحویل بین ۲ الی ۴ روز کاری در تمام نقاط ایران",
                    is_active=True,
                    sort_order=2,
                ),
                ShippingMethod(
                    title="تحویل حضوری در فروشگاه",
                    cost_irr=0,
                    description="مراجعه حضوری به دفتر فروشگاه جهت تحویل سفارش",
                    is_active=True,
                    sort_order=3,
                ),
            ]
            session.add_all(default_methods)
            await session.commit()

        # Seed default payment accounts if empty
        from app.models.card import BankCard

        card_res = await session.execute(select(BankCard))
        existing_card = card_res.scalars().first()
        if not existing_card:
            default_accounts = [
                BankCard(
                    gateway_type="IRANIAN_CARD",
                    currency="IRT",
                    card_number="6037991812345678",
                    cardholder_name="علی محمدی",
                    bank_name="بانک ملی ایران",
                    iban="IR120170000000123456789012",
                    is_active=True,
                ),
                BankCard(
                    gateway_type="PAYPAL",
                    currency="USD",
                    card_number="pay@storebot.com",
                    cardholder_name="Store Bot Global LLC",
                    bank_name="PayPal",
                    instructions="لطفاً شناسه سفارش را در قسمت Note پرداخت پی‌پال درج فرمایید.",
                    is_active=True,
                ),
                BankCard(
                    gateway_type="VISA",
                    currency="USD",
                    card_number="4111222233334444",
                    cardholder_name="Global Trade Admin",
                    bank_name="Chase Visa",
                    iban="US33CHAS12345678901234",
                    instructions="واریز مستقیم ارزی با ویزا کارت",
                    is_active=True,
                ),
                BankCard(
                    gateway_type="MASTERCARD",
                    currency="EUR",
                    card_number="5500000000000004",
                    cardholder_name="Global Trade Europe",
                    bank_name="Citibank Europe MasterCard",
                    iban="DE89370400440532013000",
                    instructions="واریز دلاری / یورویی با مسترکارت بین‌المللی",
                    is_active=True,
                ),
            ]
            session.add_all(default_accounts)
            await session.commit()

        # Seed default generic e-commerce categories and products if empty
        from app.models.product import Category, Product

        cat_res = await session.execute(select(Category))
        existing_cat = cat_res.scalars().first()
        if not existing_cat:
            c_cat1 = Category(
                name="📁 کالای دیجیتال و لوازم جانبی",
                description="انواع لوازم جانبی، گجت‌ها و تجهیزات الکترونیکی",
                is_active=True,
            )
            c_cat2 = Category(
                name="📁 مد، پوشاک و اکسسوری",
                description="انواع پوشاک، کیف، کفش و اکسسوری‌های کاربردی",
                is_active=True,
            )
            c_cat3 = Category(
                name="📁 خانه، آشپزخانه و دکوراسیون",
                description="ملزومات کاربردی، دکوراتیو و لوازم خانگی مدرن",
                is_active=True,
            )
            c_cat4 = Category(
                name="📁 زیبایی، سلامت و بهداشت",
                description="محصولات مراقبتی، بهداشتی و سلامت شخصی",
                is_active=True,
            )
            c_cat5 = Category(
                name="📁 کالای نمونه و تستی",
                description="دسته‌بندی نمونه جهت تست و بررسی اولیه سیستم",
                is_active=True,
            )

            session.add_all([c_cat1, c_cat2, c_cat3, c_cat4, c_cat5])
            await session.commit()

            # Add sample generic products
            sample_generic_products = [
                Product(
                    category_id=c_cat1.id,
                    title="هدفون بی‌سیم بلوتوثی پرو (Wireless Pro Headphone)",
                    brand="برند نمونه الف",
                    tags="دیجیتال, پرفروش, بی‌سیم, هدفون",
                    description="هدفون باکیفیت با قابلیت حذف نویز فعال، صدای تفکیک‌شده و باتری با دوام تا ۳۰ ساعت پخش مداوم.",
                    base_price_usd=45.0,
                    current_price_irr=4950000,
                    stock_quantity=25,
                    is_active=True,
                ),
                Product(
                    category_id=c_cat1.id,
                    title="ساعت هوشمند مانیتورینگ سلامت (Smart Watch Active)",
                    brand="برند نمونه ب",
                    tags="اسمارت_واچ, گجت, ورزشی, پرفروش",
                    description="ساعت هوشمند با سنسور ضربان قلب، پایش خواب، ضدآب و سازگار با سیستم‌عامل‌های اندروید و iOS.",
                    base_price_usd=35.0,
                    current_price_irr=3850000,
                    stock_quantity=20,
                    is_active=True,
                ),
                Product(
                    category_id=c_cat2.id,
                    title="کوله پشتی ضدآب مسافرتی و لپ‌تاپ (Travel Backpack)",
                    brand="برند نمونه ج",
                    tags="کوله, مسافرتی, ضدآب, لپ‌تاپ",
                    description="کوله پشتی جادار و ارگونومیک با محفظه اختصاصی محافظ لپ‌تاپ و پورت شارژ اکسترنال.",
                    base_price_usd=22.0,
                    current_price_irr=2420000,
                    stock_quantity=30,
                    is_active=True,
                ),
                Product(
                    category_id=c_cat3.id,
                    title="فلاسک حرارتی استیل دو جداره ۵۰۰ میلی‌لیتر (Thermal Flask)",
                    brand="برند نمونه د",
                    tags="فلاسک, استیل, دوجداره, کاربردی",
                    description="فلاسک استیل با قابلیت حفظ دمای مایعات گرم و سرد تا ۲۴ ساعت و بدون نشتی.",
                    base_price_usd=12.0,
                    current_price_irr=1320000,
                    stock_quantity=40,
                    is_active=True,
                ),
                Product(
                    category_id=c_cat4.id,
                    title="ماساژور شارژی پرتابل بدن (Portable Body Massager)",
                    brand="برند نمونه ه",
                    tags="سلامت, ماساژور, شارژی, کاربردی",
                    description="ماساژور سبک و خوش‌دست با ۶ سرعت مختلف و سرهای قابل تعویض مناسب رفع خستگی عضلانی.",
                    base_price_usd=28.0,
                    current_price_irr=3080000,
                    stock_quantity=15,
                    is_active=True,
                ),
                Product(
                    category_id=c_cat5.id,
                    title="محصول نمونه تستی ۱ (Sample Product 1)",
                    brand="برند نمونه الف",
                    tags="نمونه, تست, استاندارد",
                    description="کالای نمونه استاندارد جهت تست فرآیند خرید، سبد خرید و صدور فاکتور در فروشگاه.",
                    base_price_usd=10.0,
                    current_price_irr=1100000,
                    stock_quantity=50,
                    is_active=True,
                ),
                Product(
                    category_id=c_cat5.id,
                    title="محصول نمونه تستی ۲ (Sample Product 2)",
                    brand="برند نمونه ب",
                    tags="نمونه, تست, ویژه",
                    description="کالای نمونه دوم جهت تست تغییرات نرخ ارز، انبارداری و قیمت‌گذاری خودکار.",
                    base_price_usd=18.0,
                    current_price_irr=1980000,
                    stock_quantity=35,
                    is_active=True,
                ),
                Product(
                    category_id=c_cat5.id,
                    title="کالای متغیر تستی (سایز و رنگ) (Variable Sample)",
                    brand="برند نمونه ج",
                    tags="متغیر, نمونه, تستی",
                    description="محصول نمونه متغیر جهت آزمایش انتخاب رنگ و سایز و تخصیص قیمت‌های متفاوت.",
                    base_price_usd=25.0,
                    current_price_irr=2750000,
                    stock_quantity=20,
                    is_active=True,
                ),
            ]
            session.add_all(sample_generic_products)
            await session.commit()

        # Seed default brands if table is empty
        try:
            from app.models.product import Brand
            from app.services.seo import persian_slugify

            b_res = await session.execute(select(Brand))
            if not b_res.scalars().first():
                seed_brands = [
                    ("برند نمونه الف", "تجهیزات الکترونیکی و دیجیتال استاندارد"),
                    ("برند نمونه ب", "تولیدکننده ابزارهای هوشمند و گجت‌های پوشیدنی"),
                    ("برند نمونه ج", "طراحی و تولید لوازم مسافرتی، کیف و اکسسوری"),
                    ("برند نمونه د", "ملزومات کاربردی زندگی روزمره و تجهیزات دوجداره"),
                    ("برند نمونه ه", "محصولات بهداشت، ماساژ و سلامت شخصی"),
                    ("برند نمونه و", "تولیدکننده تجهیزات مدرن خانگی و دکوراسیون"),
                    ("برند نمونه ز", "برند نوآور در عرضه کالاهای کاربردی و اکسسوری"),
                    (
                        "برند نمونه ح",
                        "تولید و عرضه ملزومات سبک زندگی با استانداردهای کیفی",
                    ),
                ]
                for b_name, b_desc in seed_brands:
                    session.add(
                        Brand(
                            name=b_name,
                            slug=persian_slugify(b_name),
                            description=b_desc,
                            is_active=True,
                            is_featured=True,
                        )
                    )
                await session.commit()
        except Exception:
            pass
