import asyncio
import json
import logging
from sqlalchemy import text
from app.database import get_session_context, init_db
from app.models.product import Category, Product
from app.models.shipping import ShippingMethod
from app.models.card import BankCard

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("seed_catering")

CATEGORIES_DATA = [
    {
        "name": "غذاهای اصلی و چلوخورشت",
        "name_ar": "أطباق الأرز الرئيسية",
        "name_en": "Main Rice Specialties",
        "description": "انواع چلو، پلوهای سنتی ایرانی با گوشت گرم و زعفران اعلا",
    },
    {
        "name": "خوراک و غذاهای نانی",
        "name_ar": "أطباق خفيفة منزلية",
        "name_en": "Homestyle Specials",
        "description": "کتلت خانگی، کوکو و خوراک‌های سنتی",
    },
    {
        "name": "سالاد و پیش‌غذا",
        "name_ar": "مقبلات وسلطات",
        "name_en": "Salads & Appetizers",
        "description": "سالاد شیرازی، ماست و خیار و زیتون پرورده رودبار",
    },
    {
        "name": "نوشیدنی‌ها",
        "name_ar": "مشروبات",
        "name_en": "Beverages",
        "description": "دوغ محلی نعنایی و شربت سنتی زعفران",
    },
    {
        "name": "دسر و شیرینی",
        "name_ar": "حلويات",
        "name_en": "Desserts",
        "description": "شله‌زرد زعفرانی و دسرهای اصیل",
    },
]

PRODUCTS_DATA = [
    {
        "category_idx": 0,
        "title": "باقالی‌پلو با گوشت بره مجلسی و زعفران اعلا",
        "title_ar": "باقلا بلو باللحم الضأن مع الأرز الزعفراني",
        "title_en": "Baghali Polo with Slow-Cooked Lamb Shank & Saffron Rice",
        "description": "برنج ممتاز ایرانی دم‌کشیده با شوید و باقالی تازه همراه با ران بره زعفرانی پخته‌شده با سس مخصوص",
        "description_ar": "أرز زعفراني فاخر مع الشبت والباقلاء الطازجة ولحم الضأن الطري المطهو ببطء مع التوابل الإيرانية",
        "description_en": "Traditional Persian dill & fava bean rice topped with premium saffron, served with melt-in-mouth lamb shank.",
        "days": ["saturday", "tuesday", "friday"],
        "price_baisa": 3800,  # 3.800 OMR
        "stock": 50,
        "image_url": "https://images.unsplash.com/photo-1544025162-d76694265947?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 0,
        "title": "کباب تابه‌ای مخصوص تهرانی با کته زعفرانی",
        "title_ar": "كباب تاوه طهراني مع أرز كته زعفراني بالزبدة",
        "title_en": "Pan-Seared Persian Kabab Tabei with Butter Saffron Rice",
        "description": "کباب تابه‌ای خانگی با گوشت چرخ‌کرده گوساله و گوسفندی، سماق، پیاز و سس گوجه تفت‌داده با کته کره‌ای",
        "description_ar": "كباب اللحم البقري والضأن المتبل المطهو في المقلاة مع صلصة الطماطم الغنية وأرز الكته بالزعفران",
        "description_en": "Pan-fried minced beef and lamb skewers with caramelized tomatoes and rich buttered saffron rice.",
        "days": ["sunday", "wednesday"],
        "price_baisa": 3200,  # 3.200 OMR
        "stock": 60,
        "image_url": "https://images.unsplash.com/photo-1555939594-58d7cb561ad1?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 0,
        "title": "اکبر جوجه اصیل با رب انار ترش و کته زعفرانی",
        "title_ar": "دجاج أكبر جوجة الإيراني مع صلصة الرمان الجبلي",
        "title_en": "Authentic Akbar Joojeh with Wild Pomegranate Glaze",
        "description": "مرغ جوان سرخ‌شده در کره حیوانی اعلا با سس رب انار محلی ملس و کته زعفرانی",
        "description_ar": "نصف دجاجة محمرة بزبدة طبيعية مع دبس الرمان الحامض الفاخر وأرز كته زعفراني",
        "description_en": "Tender young chicken pan-roasted in clarified butter, accompanied by wild pomegranate dip and fragrant rice.",
        "days": ["saturday", "monday", "thursday"],
        "price_baisa": 3400,  # 3.400 OMR
        "stock": 45,
        "image_url": "https://images.unsplash.com/photo-1598515214211-89d3c73ae83b?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 1,
        "title": "کتلت خانگی تهرانی با سس گوجه، خیارشور و نان تازه",
        "title_ar": "كتلِت لحم منزلي مع المخلل والخبز الطازج",
        "title_en": "Crispy Persian Beef Cutlets with Pickles & Warm Bread",
        "description": "کتلت‌های ترد و لطیف گوشت و سیب‌زمینی به روش اصیل خانگی همراه با سبزیجات تازه، خیارشور و گوجه",
        "description_ar": "أقراص كتلِت اللحم المقرمشة بالبطاطس والأعشاب، تقدم مع الخيار المخلل والطماطم والخبز الطازج",
        "description_en": "Savory crispy beef and potato patties infused with turmeric and onions, served with pickles and bread.",
        "days": ["sunday", "tuesday", "thursday"],
        "price_baisa": 2600,  # 2.600 OMR
        "stock": 50,
        "image_url": "https://images.unsplash.com/photo-1529042410759-befb1204b468?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 0,
        "title": "زرشک‌پلو مجلسی با ران مرغ سرخ‌شده زعفرانی",
        "title_ar": "أرز بالزرشك (زريشك بلو) مع دجاج زعفراني محمر",
        "title_en": "Zereshk Polo with Saffron Braised Chicken & Barberries",
        "description": "برنج زعفرانی ایرانی مزین به زرشک تفت‌داده در کره با خلال پسته و ران مرغ مغزپخت در سس زعفران",
        "description_ar": "أرز فاخر مزين بحبات الزرشك والفستق مع فخذ دجاج محمر في مرق الزعفران اللذيذ",
        "description_en": "Persian jeweled barberry rice with sweet-tart ruby berries, pistachios, and slow-braised saffron chicken.",
        "days": ["monday", "wednesday", "friday"],
        "price_baisa": 2900,  # 2.900 OMR
        "stock": 70,
        "image_url": "https://images.unsplash.com/photo-1563379091339-03b21ab4a4f8?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 0,
        "title": "خورش قورمه‌سبزی جاافتاده با گوشت گوسفندی و لیمو عمانی",
        "title_ar": "يخنة قورمة سبزي بالأعشاب ولحم الضأن مع الليمون العماني",
        "title_en": "Traditional Ghormeh Sabzi with Tender Lamb & Omani Dried Lime",
        "description": "سبزی قورمه سرخ‌شده حسابی با لوبیای قرمز، گوشت گوسفندی لذیذ، لیمو عمانی معطر و کته زعفرانی",
        "description_ar": "أشهر يخنة إيرانية من سبعة أعشاب مقلية بعناية مع لحم الخروف واللوبياء والليمون العماني الأسود",
        "description_en": "Iran's national herb stew featuring slow-braised lamb, kidney beans, and aromatic sun-dried black limes.",
        "days": ["saturday", "monday", "wednesday"],
        "price_baisa": 3300,  # 3.300 OMR
        "stock": 60,
        "image_url": "https://images.unsplash.com/photo-1547496502-affa22d38842?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 0,
        "title": "لوبیاپلو سنتی با گوشت تکه‌ای راسته و دارچین",
        "title_ar": "لوبيا بلو بالفاصوليا الخضراء ولحم العجل والقرفة",
        "title_en": "Loobia Polo (Green Bean Rice) with Tender Beef & Cinnamon",
        "description": "لوبیاپلو اصیل تهرانی با تکه‌های گوشت راسته گوساله، لوبیای سبز ترد، زعفران و دارچین اعلا",
        "description_ar": "أرز متبل بصلصة الطماطم والفاصوليا الخضراء الطازجة وقطع اللحم مع لمسة القرفة والزعفران",
        "description_en": "Fragrant layered rice with tender beef chunks, fresh green beans, cinnamon, and golden saffron crust.",
        "days": ["sunday", "tuesday"],
        "price_baisa": 2800,  # 2.800 OMR
        "stock": 40,
        "image_url": "https://images.unsplash.com/photo-1512058564366-18510be2db19?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 0,
        "title": "ته‌چین مرغ و بادمجان قالبی طلایی",
        "title_ar": "ته تشين الدجاج والباذنجان المقرمش بالزعفران",
        "title_en": "Golden Saffron Tahchin with Chicken & Layered Eggplant",
        "description": "ته‌چین قالبی برشته با ماست چکیده، زرشک، مرغ ریش‌شده و لایه‌های بادمجان تفت‌داده در زعفران",
        "description_ar": "كعكة أرز الزعفران الذهبية المقرمشة المحشوة بالدجاج المتبل والباذنجان والزرشك والزبادي",
        "description_en": "Crispy baked saffron rice cake layered with spiced chicken, caramelized eggplant, and barberries.",
        "days": ["thursday", "friday"],
        "price_baisa": 3500,  # 3.500 OMR
        "stock": 35,
        "image_url": "https://images.unsplash.com/photo-1565299585323-38d6b0865b47?w=800&auto=format&fit=crop&q=80",
    },
    # Everyday Accompaniments (Salads, Drinks, Desserts)
    {
        "category_idx": 2,
        "title": "سالاد شیرازی اصیل با آبغوره سنتی و نعناع",
        "title_ar": "سلطة شيرازية أصلية بالنعناع الجاف وزيت الزيتون",
        "title_en": "Authentic Shirazi Salad with Sun-Dried Mint & Verjuice",
        "description": "خیار، گوجه فرنگی و پیاز قرمز نگینی ریز همراه با نعناع خشک، روغن زیتون بکر و آبغوره طبیعی",
        "description_ar": "سلطة الخيار والطماطم والبصل المفرومة ناعماً مع النعناع وزيت الزيتون والليمون الحامض",
        "description_en": "Finely diced Persian cucumbers, ripe tomatoes, and red onions dressed with sour verjuice and mint.",
        "days": ["all"],
        "price_baisa": 800,  # 0.800 OMR
        "stock": 100,
        "image_url": "https://images.unsplash.com/photo-1540420773420-3366772f4999?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 2,
        "title": "ماست و خیار مجلسی با گردو، کشمش و گل‌سرخ",
        "title_ar": "لبن بالخيار والنعناع مع الجوز وبتلات الورد",
        "title_en": "Mast-o-Khiar (Chilled Yogurt Cucumber with Walnuts)",
        "description": "ماست چکیده پرچرب با خیار رنده‌شده، مغز گردوی خردشده، کشمش پلویی، نعناع و گل‌محمدی کاشان",
        "description_ar": "زبادي كريمي مصفى مع الخيار المبشور، قطع الجوز، الزبيب وبتلات الورد المحمدي",
        "description_en": "Strained thick yogurt folded with grated cucumbers, crushed walnuts, raisins, and dried rose petals.",
        "days": ["all"],
        "price_baisa": 900,  # 0.900 OMR
        "stock": 100,
        "image_url": "https://images.unsplash.com/photo-1505576399279-565b52d4ac71?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 2,
        "title": "زیتون پرورده اعلای گیلان با گردو و رب انار",
        "title_ar": "زيتون برورده (زيتون متبل بالجوز ودبس الرمان)",
        "title_en": "Zeytoon Parvardeh (Marinated Olives with Walnuts & Pomegranate)",
        "description": "زیتون بی‌هسته مخلوط با مغز گردوی سابیده، رب انار ترش، چوچاق، گلپر و سیر تازه",
        "description_ar": "حبات الزيتون منزوعة النوى متبلة بدبس الرمان والجوز المطحون والأعشاب الإيرانية العطرية",
        "description_en": "Pitted green olives marinated in crushed walnuts, tart pomegranate molasses, garlic, and wild herbs.",
        "days": ["all"],
        "price_baisa": 1200,  # 1.200 OMR
        "stock": 80,
        "image_url": "https://images.unsplash.com/photo-1533089860892-a7c6f0a88666?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 3,
        "title": "شربت زعفران و گلاب ناب با تخم شربتی",
        "title_ar": "شراب الزعفران وماء الورد مع بذور الريحان",
        "title_en": "Saffron & Rosewater Nectar Cooler with Basil Seeds",
        "description": "نوشیدنی گوارای خنک تهیه شده با زعفران سرگل قائنات، گلاب دوآتشه و تخم شربتی",
        "description_ar": "مشروب منعش بارد بالزعفران الإيراني الفاخر وماء الورد الطبيعي وبذور الريحان المهدئة",
        "description_en": "A cooling elixir infused with premium bloomed saffron, pure rosewater, and hydrated basil seeds.",
        "days": ["all"],
        "price_baisa": 900,  # 0.900 OMR
        "stock": 100,
        "image_url": "https://images.unsplash.com/photo-1513558161293-cdaf765ed2fd?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 3,
        "title": "دوغ محلی نعنایی سنتی با پونه کوهی",
        "title_ar": "دوغ إيراني تقليدي بالنعناع (عيران بالنعناع)",
        "title_en": "Traditional Persian Mint Dough (Herbal Yogurt Drink)",
        "description": "دوغ دست‌ساز طبیعی با ماست ترش محلی، عطر نعناع خشک و پونه کوهی",
        "description_ar": "مشروب اللبن الزبادي الطبيعي المنعش بنكهة النعناع والزعتر البري",
        "description_en": "Chilled savory probiotic yogurt drink blended with dried mountain mint and sea salt.",
        "days": ["all"],
        "price_baisa": 700,  # 0.700 OMR
        "stock": 150,
        "image_url": "https://images.unsplash.com/photo-1589733955941-5eeaf752f6dd?w=800&auto=format&fit=crop&q=80",
    },
    {
        "category_idx": 4,
        "title": "شله‌زرد سنتی با زعفران اعلا، خلال بادام و دارچین",
        "title_ar": "شله زرد (حلوى الأرز بالزعفران وماء الورد والمكسرات)",
        "title_en": "Sholeh Zard (Persian Saffron Rice Pudding with Pistachios)",
        "description": "دسر سنتی زعفرانی لطیف با برنج نیم‌دانه طارم، خلال بادام، هل، گلاب و تزیین دارچین و خلال پسته",
        "description_ar": "حلوى أرز كلاسيكية مخملية غنية بالزعفران وماء الورد والهيل ومزينة بالقرفة والفستق",
        "description_en": "Silky Persian saffron and rosewater rice pudding garnished with cinnamon dust and slivered almonds.",
        "days": ["all"],
        "price_baisa": 1100,  # 1.100 OMR
        "stock": 60,
        "image_url": "https://images.unsplash.com/photo-1551024709-8f23befc6f87?w=800&auto=format&fit=crop&q=80",
    },
]


async def seed():
    await init_db()
    async with get_session_context() as session:
        logger.info("Cleaning old products and categories for Matbakh Jeesa...")
        await session.execute(text("DELETE FROM order_items"))
        await session.execute(text("DELETE FROM product_variations"))
        await session.execute(text("DELETE FROM products"))
        await session.execute(text("DELETE FROM categories"))
        await session.flush()

        logger.info("Creating catering categories...")
        cat_map = []
        for cat_data in CATEGORIES_DATA:
            cat = Category(
                name=cat_data["name"],
                description=cat_data["description"],
                is_active=True,
            )
            session.add(cat)
            await session.flush()
            cat_map.append(cat)

        logger.info("Inserting catering dishes with weekly availability...")
        for p in PRODUCTS_DATA:
            cat = cat_map[p["category_idx"]]
            prod = Product(
                title=p["title"],
                title_ar=p["title_ar"],
                title_en=p["title_en"],
                description=p["description"],
                description_ar=p["description_ar"],
                description_en=p["description_en"],
                category_id=cat.id,
                brand="مطبخ جَيْساء",
                tags="ناهار_روزانه,کترینگ_عمان,اصیل_ایرانی",
                available_days=json.dumps(p["days"]),
                current_price_irr=p[
                    "price_baisa"
                ],  # Stored in Baisa (1 OMR = 1,000 Baisa)
                base_price_usd=round(p["price_baisa"] / 385.0, 2),  # approx USD rate
                stock_quantity=p["stock"],
                is_active=True,
                image_url=p["image_url"],
            )
            session.add(prod)

        # Shipping Methods for Muscat
        logger.info("Ensuring Muscat courier shipping method exists...")
        await session.execute(text("DELETE FROM shipping_methods"))
        muscat_courier = ShippingMethod(
            title="توصيل مسقط السريع (پیک ناهار گرم مسقط)",
            cost_irr=1000,  # 1.000 OMR
            description="تحویل روزانه در بازه ۱۲:۰۰ الی ۱۵:۰۰ با پیک مجهز",
            is_active=True,
            sort_order=1,
        )
        session.add(muscat_courier)

        # Bank Muscat account for Bank Transfer
        logger.info("Ensuring Bank Muscat payment card exists...")
        await session.execute(text("DELETE FROM bank_cards"))
        bank_muscat = BankCard(
            bank_name="Bank Muscat (بنك مسقط)",
            card_number="0423 0123 4567 8901",
            cardholder_name="Matbakh Jeesa Catering",
            is_active=True,
            currency="OMR",
            gateway_type="BANK_TRANSFER",
            instructions="يرجى تحويل المبلغ عبر تطبيق بنك مسقط وإرفاق صورة الإشعار في الطلب.",
        )
        session.add(bank_muscat)

        await session.commit()
        logger.info("Catering catalog seeded successfully!")


if __name__ == "__main__":
    asyncio.run(seed())
