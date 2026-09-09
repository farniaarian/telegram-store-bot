from typing import AsyncGenerator
from contextlib import asynccontextmanager
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import declarative_base

from app.config import settings

# Create async engine
# sqlite requires check_same_thread=False
connect_args = {}
if "sqlite" in settings.DATABASE_URL:
    connect_args["check_same_thread"] = False

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    connect_args=connect_args,
    future=True
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)

Base = declarative_base()

_db_initialized = False

async def ensure_db_ready():
    global _db_initialized
    if not _db_initialized:
        try:
            await init_db()
            _db_initialized = True
        except Exception as e:
            import logging
            logging.getLogger("store_bot.database").warning(f"ensure_db_ready encountered error: {e}")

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
    import app.models.user
    import app.models.product
    import app.models.order
    import app.models.card
    import app.models.setting
    import app.models.shipping
    import app.models.wallet
    import app.models.coupon
    import app.models.broadcast
    import app.models.ticket
    import app.models.review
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
            ],
            "product_variations": [
                ("wholesale_price_usd", "FLOAT"),
                ("wholesale_price_irr", "BIGINT"),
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
            ]
        }

        for table_name, columns in migrations.items():
            if table_name in existing_tables:
                existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
                for col_name, col_type in columns:
                    if col_name not in existing_cols:
                        try:
                            connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))
                        except Exception:
                            pass

        # Sanitize any NULLs in users table to prevent NoneType comparisons and template crashes
        if "users" in existing_tables:
            try:
                connection.execute(text("UPDATE users SET wallet_balance_irr = 0 WHERE wallet_balance_irr IS NULL"))
                connection.execute(text("UPDATE users SET customer_type = 'RETAIL' WHERE customer_type IS NULL"))
                connection.execute(text("UPDATE users SET preferred_currency = 'IRT' WHERE preferred_currency IS NULL"))
                connection.execute(text("UPDATE users SET is_blocked = 0 WHERE is_blocked IS NULL"))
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
                    sort_order=1
                ),
                ShippingMethod(
                    title="پست پیشتاز (سراسر کشور)",
                    cost_irr=40000,
                    description="تحویل بین ۲ الی ۴ روز کاری در تمام نقاط ایران",
                    is_active=True,
                    sort_order=2
                ),
                ShippingMethod(
                    title="تحویل حضوری در فروشگاه",
                    cost_irr=0,
                    description="مراجعه حضوری به دفتر فروشگاه جهت تحویل سفارش",
                    is_active=True,
                    sort_order=3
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
                    is_active=True
                ),
                BankCard(
                    gateway_type="PAYPAL",
                    currency="USD",
                    card_number="pay@storebot.com",
                    cardholder_name="Store Bot Global LLC",
                    bank_name="PayPal",
                    instructions="لطفاً شناسه سفارش را در قسمت Note پرداخت پی‌پال درج فرمایید.",
                    is_active=True
                ),
                BankCard(
                    gateway_type="VISA",
                    currency="USD",
                    card_number="4111222233334444",
                    cardholder_name="Global Trade Admin",
                    bank_name="Chase Visa",
                    iban="US33CHAS12345678901234",
                    instructions="واریز مستقیم ارزی با ویزا کارت",
                    is_active=True
                ),
                BankCard(
                    gateway_type="MASTERCARD",
                    currency="EUR",
                    card_number="5500000000000004",
                    cardholder_name="Global Trade Europe",
                    bank_name="Citibank Europe MasterCard",
                    iban="DE89370400440532013000",
                    instructions="واریز دلاری / یورویی با مسترکارت بین‌المللی",
                    is_active=True
                ),
            ]
            session.add_all(default_accounts)
            await session.commit()

        # Seed default Pet Shop categories and products if empty
        from app.models.product import Category, Product
        cat_res = await session.execute(select(Category))
        existing_cat = cat_res.scalars().first()
        if not existing_cat:
            c_cat = Category(name="🐱 غذای گربه", description="انواع غذای خشک، پوچ و کنسرو گربه", is_active=True)
            c_dog = Category(name="🐶 غذای سگ", description="انواع غذای خشک، کنسرو و پته سگ", is_active=True)
            c_treats = Category(name="🦴 تشویقی و اسنک", description="تشویقی‌های مدادی، دورپیچ و بیسکویت", is_active=True)
            c_hygiene = Category(name="🏖 خاک بستر و بهداشتی", description="خاک گربه، شامپو و پد بهداشتی", is_active=True)
            c_supp = Category(name="💊 ویتامین و مکمل", description="خمیر مالت، قطره مولتی‌ویتامین و مفاصل", is_active=True)
            c_acc = Category(name="🎾 لوازم نگهداری و بازی", description="باکس حمل، ظرف غذا و اسباب‌بازی", is_active=True)

            session.add_all([c_cat, c_dog, c_treats, c_hygiene, c_supp, c_acc])
            await session.commit()

            # Add sample pet products
            sample_pet_products = [
                Product(
                    category_id=c_cat.id,
                    title="غذای خشک گربه عقیم‌شده رویال کنین (Royal Canin Sterilised 2kg)",
                    brand="رویال کنین",
                    tags="غذای_خشک, عقیم_شده, پرفروش, گربه",
                    description="فرمول اختصاصی برای کنترل وزن و سلامت مجاری ادراری گربه‌های عقیم‌شده.",
                    base_price_usd=28.0,
                    current_price_irr=3100000,
                    stock_quantity=15,
                    is_active=True
                ),
                Product(
                    category_id=c_dog.id,
                    title="غذای خشک سگ بالغ رفلکس پلاس مینی (Reflex Plus Mini Adult 3kg)",
                    brand="رفلکس",
                    tags="غذای_خشک, سگ, نژاد_کوچک, پرفروش",
                    description="حاوی گوشت مرغ و برنج با کروکت‌های متناسب با فک سگ‌های نژاد کوچک.",
                    base_price_usd=22.0,
                    current_price_irr=2450000,
                    stock_quantity=20,
                    is_active=True
                ),
                Product(
                    category_id=c_cat.id,
                    title="پوچ گربه رویال کنین مدل اینستینکتور (Royal Canin Instinctive Gravy 85g)",
                    brand="رویال کنین",
                    tags="پوچ, سوپ, گربه, خوش_خوراک",
                    description="تکه‌های گوشت در سس لذیذ، بسیار خوش‌خوراک برای سخت‌پسندترین گربه‌ها.",
                    base_price_usd=2.2,
                    current_price_irr=250000,
                    stock_quantity=50,
                    is_active=True
                ),
                Product(
                    category_id=c_treats.id,
                    title="تشویقی مدادی گربه جیم کت با طعم سالمون و قزل‌آلا (GimCat Sticks)",
                    brand="جیم کت",
                    tags="تشویقی, مدادی, گربه, پرفروش",
                    description="حاوی بیش از ۹۰٪ گوشت و ماهی خالص بدون قند افزوده و غلات.",
                    base_price_usd=4.5,
                    current_price_irr=500000,
                    stock_quantity=35,
                    is_active=True
                ),
                Product(
                    category_id=c_dog.id,
                    title="کنسرو پته سگ شایر با طعم گوشت گوساله (Shayer 400g)",
                    brand="شایر",
                    tags="کنسرو, سگ, گوشت, پته",
                    description="کنسرو طبیعی بدون مواد نگهدارنده سرشار از پروتئین و مواد معدنی.",
                    base_price_usd=1.8,
                    current_price_irr=195000,
                    stock_quantity=40,
                    is_active=True
                ),
                Product(
                    category_id=c_hygiene.id,
                    title="خاک بستر گربه کربن‌دار سوپر کلامپ مانلی (Maneli Super Clump 10L)",
                    brand="مانلی",
                    tags="خاک_گربه, ضد_بو, سوپر_کلامپ, پرفروش",
                    description="کلامپینگ فوق‌العاده سریع با کربن فعال جهت جذب ۱۰۰٪ بو و گردوغبار صفر.",
                    base_price_usd=6.0,
                    current_price_irr=680000,
                    stock_quantity=25,
                    is_active=True
                ),
                Product(
                    category_id=c_supp.id,
                    title="خمیر مالت آنتی هربال گربه جیم کت (GimCat Malt-Soft Extra 100g)",
                    brand="جیم کت",
                    tags="مالت, آنتی_هربال, مکمل, گربه",
                    description="دفع طبیعی گلوله‌های مویی انباشته‌شده در معده گربه با فیبر بالا.",
                    base_price_usd=9.5,
                    current_price_irr=1080000,
                    stock_quantity=18,
                    is_active=True
                ),
                Product(
                    category_id=c_dog.id,
                    title="غذای خشک توله سگ ژرمن شپرد جوزرا (Josera Puppy 15kg)",
                    brand="جوزرا",
                    tags="پاپی, غذای_خشک, جوزرا, سگ",
                    description="فرمول سوپرپریمیوم ساخت آلمان مناسب رشد استخوان‌ها و عضلات توله سگ.",
                    base_price_usd=75.0,
                    current_price_irr=8400000,
                    stock_quantity=8,
                    is_active=True
                ),
            ]
            session.add_all(sample_pet_products)
            await session.commit()

        # Backfill brands & tags for any existing products that lack them
        try:
            p_res = await session.execute(select(Product))
            db_products = p_res.scalars().all()
            brand_map = [
                ("رویال کنین", "رویال کنین"), ("royal canin", "رویال کنین"),
                ("رفلکس", "رفلکس"), ("reflex", "رفلکس"),
                ("جیم کت", "جیم کت"), ("gimcat", "جیم کت"),
                ("شایر", "شایر"), ("shayer", "شایر"),
                ("مانلی", "مانلی"), ("maneli", "مانلی"),
                ("جوزرا", "جوزرا"), ("josera", "جوزرا"),
                ("هپی کت", "هپی کت"), ("happy cat", "هپی کت"),
                ("ونپی", "ونپی"), ("wanpy", "ونپی"),
                ("فریسکیز", "فریسکیز"), ("friskies", "فریسکیز"),
                ("سلبن", "سلبن"), ("celebon", "سلبن"),
                ("نوتری پت", "نوتری پت"), ("nutripet", "نوتری پت"),
            ]
            tag_map = [
                ("غذای خشک", "غذای_خشک"),
                ("کنسرو", "کنسرو"),
                ("پوچ", "پوچ"),
                ("سوپ", "سوپ"),
                ("تشویقی", "تشویقی"),
                ("خاک", "خاک_گربه"),
                ("مالت", "مالت"),
                ("مکمل", "مکمل"),
                ("گربه", "گربه"),
                ("سگ", "سگ"),
                ("عقیم", "عقیم_شده"),
                ("توله", "پاپی"),
                ("پاپی", "پاپی"),
            ]
            changed = False
            for prod in db_products:
                if not prod.brand:
                    t_lower = (prod.title or "").lower()
                    for kw, b_val in brand_map:
                        if kw.lower() in t_lower:
                            prod.brand = b_val
                            changed = True
                            break
                if not prod.tags:
                    t_lower = (prod.title or "").lower()
                    found = []
                    for kw, t_val in tag_map:
                        if kw.lower() in t_lower and t_val not in found:
                            found.append(t_val)
                    if found:
                        prod.tags = ", ".join(found)
                        changed = True
            if changed:
                await session.commit()
        except Exception:
            pass

        # Seed default brands if table is empty
        try:
            from app.models.product import Brand
            from app.services.seo import persian_slugify
            b_res = await session.execute(select(Brand))
            if not b_res.scalars().first():
                seed_brands = [
                    ("رویال کنین", "تخصصی‌ترین برند فرانسوی غذای سگ و گربه"),
                    ("رفلکس", "برند پرطرفدار سوپرپرمیوم با فرمولاسیون متعادل"),
                    ("جیم کت", "تولیدکننده تخصصی انواع خمیر مالت و تشویقی‌های لذیذ"),
                    ("جوزرا", "غذای باکیفیت و ارگانیک آلمانی برای حیوانات خانگی"),
                    ("شایر", "کنسروها و پته‌های ۱۰۰٪ طبیعی با گوشت خالص"),
                    ("مانلی", "ملزومات نگهداری، بهداشتی و خاک بستر تخصصی"),
                    ("ونپی", "انواع اسنک‌ها و بستنی‌های خوش‌طعم و پروتئینی"),
                    ("هپی کت", "تغذیه اصیل بر پایه پروتئین‌های مغذی با طعم بی‌نظیر"),
                ]
                for b_name, b_desc in seed_brands:
                    session.add(Brand(
                        name=b_name,
                        slug=persian_slugify(b_name),
                        description=b_desc,
                        is_active=True,
                        is_featured=True
                    ))
                await session.commit()
        except Exception:
            pass
