import csv
import json
import os
import re
import zipfile
import xml.sax.saxutils as saxutils

# 1. B2 to B1 mapping (120 duplicates, 38 new products)
B2_TO_B1 = {
    '202': '75',  # رویال کیتن (پوچ 100 گرم) -> پوچ بچه گربه کیتن رویال کنین
    '203': '77',  # رویال استر (پوچ 100 گرم) -> پوچ گربه عقیم رویال کنین
    '204': '78',  # رویال پرشین ادالت (پوچ 100 گرم) -> پوچ گربه پرشین ادالت رویال کنین
    '205': None,  # رویال گسترو (پوچ 100 گرم) -> NEW (Gastrointestinal Cat Pouch)
    '206': None,  # رویال گسترو فایبر (پوچ 100 گرم) -> NEW (Gastrointestinal Fibre Response Cat Pouch)
    '207': '80',  # رویال هربال (پوچ 100 گرم) -> پوچ هربال کر ضد گلوله مویی رویال کنین
    '208': '81',  # رویال ایندور (پوچ 100 گرم) -> پوچ گربه داخل خانه ایندور رویال کنین
    '209': '82',  # رویال اینستکتیو (پوچ 100 گرم) -> پوچ خوش خوراک اینستینکتیو رویال کنین
    '210': '83',  # رویال سنسوری اسمال (پوچ 100 گرم) -> پوچ حواس گربه سنسوری اسمل رویال کنین
    '211': '84',  # رویال سنسوری مولتی (پوچ 100 گرم) -> پوچ حواس گربه سنسوری مولتی رویال کنین
    '212': '85',  # رویال سنسوری فیل (پوچ 100 گرم) -> پوچ حواس گربه سنسوری فیل رویال کنین
    '213': '86',  # رویال سنسوری تست (پوچ 100 گرم) -> پوچ حواس گربه سنسوری تست رویال کنین
    '214': '88',  # رویال بریتیش (پوچ 100 گرم) -> پوچ گربه نژاد بریتیش ادالت رویال کنین
    '215': '89',  # رویال هران اسکین (پوچ 100 گرم) -> پوچ سلامت پوست و درخشش مو هیر اند اسکین رویال کنین
    '216': '79',  # رویال یورینری SO (پوچ 100 گرم) -> پوچ درمانی مجاری ادراری یورینری اس او رویال کنین
    '217': '76',  # رویال دایجستیو (پوچ 100 گرم) -> پوچ گربه دایجستیو کر رویال کنین
    '218': '91',  # رویال مینی پاپی (پوچ) -> پوچ توله سگ نژاد کوچک مینی پاپی رویال کنین
    '219': '93',  # رویال مینی ادالت (پوچ) -> پوچ سگ بالغ نژاد کوچک مینی ادالت رویال کنین
    '220': '94',  # رویال پرمینین (پوچ) -> پوچ سگ نژاد پامرانیان ادالت رویال کنین
    '221': '92',  # رویال دایجستیو سگ (پوچ) -> پوچ سگ دایجستیو کر گوارش حساس رویال کنین
    '222': '95',  # کنسرو مادر و بیبی رویال -> کنسرو موس مادر اند بیبی رویال کنین
    '223': '96',  # کنسرو ریکاوری رویال -> کنسرو درمانی ریکاوری سگ و گربه رویال کنین
    '224': '97',  # کنسرو استارتر سگ رویال -> کنسرو استارتر موس سگ مادر اند بیبی رویال کنین
    '225': '98',  # کنسرو گسترو کیتن رویال -> کنسرو درمانی گوارشی گسترو کیتن رویال کنین
    '226': '100', # کنسرو هپاتیک رویال -> کنسرو درمانی کبد هپاتیک سگ رویال کنین
    '227': '101', # کنسرو هایپو رویال -> کنسرو درمانی ضد آلرژی هایپوآلرژنیک سگ رویال کنین
    '228': None,  # رویال یورینری کری 4 کیلویی -> NEW (Urinary Care Cat 4kg)
    '229': '102', # رویال مادر و بیبی 10 کیلویی -> غذای خشک گربه مادر اند بیبی رویال کنین 10kg
    '230': '103', # رویال استریلایز 15 کیلویی -> غذای خشک گربه عقیم رویال کنین 15kg
    '231': '107', # رویال استر زخمی 10 کیلویی -> غذای خشک گربه استریلایز ۱۰ کیلویی بسته زخمی
    '232': '105', # رویال کیتن 10 کیلویی -> غذای خشک بچه گربه کیتن ۱۰ کیلویی رویال کنین
    '233': None,  # رویال فوسی 10 کیلویی -> NEW (Savour Exigent 10kg)
    '234': None,  # رویال بریتیش 10 کیلویی -> NEW (British Shorthair 10kg)
    '235': '109', # رویال پرشین 2 کیلویی -> غذای خشک گربه پرشین ادالت ۲ کیلو
    '236': '110', # رویال پرشین کیتن 2 کیلویی -> غذای خشک بچه گربه پرشین کیتن ۲ کیلو
    '237': '111', # رویال مادر و بیبی 2 کیلویی -> غذای خشک گربه مادر اند بیبی ۲ کیلو
    '238': '112', # رویال کیتن 2 کیلویی -> غذای خشک بچه گربه کیتن ۲ کیلو
    '239': '113', # رویال هربال 2 کیلویی -> غذای خشک گربه هربال ضد گلوله مویی ۲ کیلو
    '240': '115', # رویال یورینری SO 2 کیلویی -> غذای خشک درمانی مجاری ادراری یورینری اس او ۲ کیلو
    '241': '117', # رویال استریلایز 2 کیلویی -> غذای خشک گربه عقیم ۲ کیلو
    '242': '120', # رویال هرانداسکین 2 کیلویی -> غذای خشک گربه هیر اند اسکین ۲ کیلو
    '243': None,  # رویال فیت 2 کیلویی -> NEW (Fit 32 2kg)
    '244': None,  # رویال لایت ویت 2 کیلویی -> NEW (Light Weight Care 2kg)
    '245': None,  # رویال ایندور 2 کیلویی -> NEW (Indoor 27 2kg)
    '246': '114', # رویال دنتال 2 کیلویی -> غذای خشک درمانی و مراقبت دندان دنتال ۲ کیلو
    '247': '108', # رویال فوسی 2 کیلویی -> غذای خشک گربه بدغذا فوسی سیور اگزیجنت ۲ کیلو
    '248': '122', # رویال هایپو آلرژیک سگ 2 کیلویی -> غذای خشک درمانی ضد آلرژی هایپوآلرژنیک سگ ۲ کیلو
    '249': '124', # رویال گسترو پاپ 2 کیلویی -> غذای خشک درمانی گوارشی گسترو اینتستینال پاپی ۲ کیلو
    '250': '125', # رویال پاگ ادالت 2 کیلویی -> غذای خشک سگ نژاد پاگ ادالت ۱.۵ کیلو
    '251': '126', # رویال شیتزو 2 کیلویی -> غذای خشک سگ نژاد شیتزو ادالت ۱.۵ کیلو
    '252': '127', # رویال پرمینین 2 کیلویی -> غذای خشک سگ نژاد پامرانیان ادالت ۱.۵ کیلو
    '253': '128', # رویال دیابتیک سگ 2 کیلویی -> غذای خشک درمانی دیابت دیابتیک سگ ۱.۵ کیلو
    '254': '129', # رویال مینی پاپی 2 کیلویی -> غذای خشک توله سگ نژاد کوچک مینی پاپی ۲ کیلو
    '255': '130', # رویال مینی ادالت 2 کیلویی -> غذای خشک سگ بالغ نژاد کوچک مینی ادالت ۲ کیلو
    '256': '131', # رویال کاردیاک 2 کیلویی -> غذای خشک درمانی قلب کاردیاک سگ ۲ کیلو
    '257': '133', # رویال ایکس اسمال ادالت 2 کیلویی -> غذای خشک سگ بالغ نژاد خیلی کوچک ایکس اسمال
    '258': '53',  # پودینگ جیمکت 3 طعم -> پودینگ تشویقی گربه ۳ طعم جیم کت
    '259': '54',  # پودینگ و ماست جیمکت -> پودینگ ماست و لته گربه جیم کت
    '260': '55',  # تشویقی نوتری جیمکت 60 گرمی 6 طعم -> تشویقی نوتری پاکت جیم کت ۶۰ گرمی
    '261': '56',  # تشویقی نوتری جیمکت 150 گرمی 3 طعم -> تشویقی نوتری پاکت جیم کت ۱۵۰ گرمی
    '262': '68',  # مینی استیک جیمکت 3 طعم -> تشویقی مدادی مینی استیک جیم کت
    '263': '59',  # مولتی تن جیمکت -> خمیر مولتی ویتامین و امگا ۳ ماهی تن جیم کت
    '264': '62',  # خمیر مالت جیمکت 20 گرمی -> خمیر مالت جیم کت ۲۰ گرمی
    '265': '63',  # خمیر مولتی جیمکت 20 گرمی -> خمیر مولتی ویتامین جیم کت ۲۰ گرمی
    '266': '64',  # شیر خشک گربه جیمکت -> شیر خشک تخصصی بچه گربه جیم کت ۲۰۰ گرمی
    '267': '66',  # علف گربه جیمکت 150 گرمی -> قرص تشویقی مالت و علف گربه جیم کت ۱۵۰ گرمی
    '268': '69',  # کنسرو جیمکت -> کنسرو فیله گربه شینی کت جیم کت
    '269': '67',  # قرص بیوتین جیمکت 25 گرمی -> قرص تشویقی و مکمل کاسه ای جیم کت (بیوتین)
    '270': '65',  # قرص مولتی ویتامین جیمکت 25 گرمی -> قرص تشویقی و درمانی جیم کت ۴۰ گرمی
    '271': '70',  # شیر خشک گربه بیفار -> شیر خشک لاكتول بیفار مخصوص بچه گربه ۲۰۰ گرمی
    '272': '71',  # قرص آرام بخش بیفار -> قرص آرامبخش بیفار
    '273': '72',  # تاپ تن سگ بیفار -> قرص مولتی ویتامین تاپ تن سگ بیفار
    '274': '73',  # تاپ تن گربه بیفار -> قرص مولتی ویتامین تاپ تن گربه بیفار
    '275': '74',  # مخمر 100 عددی بیفار -> قرص مخمر آبجو بیفار مخصوص پوست و مو ۱۰۰ عددی
    '276': None,  # غذا خشک ونپی گربه استریلایز تن و سالمون -> NEW
    '277': None,  # غذا خشک ونپی گربه ادالت مرغ و سالمون -> NEW
    '278': None,  # غذا خشک ونپی گربه کیتن مرغ -> NEW
    '279': None,  # غذا خشک ونپی سگ پاپی سالمون -> NEW
    '280': None,  # غذا خشک ونپی سگ پاپی مرغ -> NEW
    '281': None,  # غذا خشک ونپی سگ ادالت اردک -> NEW
    '282': None,  # غذا خشک ونپی سگ پاپی بره -> NEW
    '283': '135', # پودینگ ونپی چینی 3 طعم -> پودینگ تشویقی گربه ونپی در ۵ طعم
    '284': None,  # سوپر فود ونپی -> NEW
    '285': '136', # پوچ ونپی کینگ ویتامین 4 طعم -> پوچ گربه کینگ ویتامین ونپی در ۴ طعم
    '286': '137', # پودینگ ونپی سگ انگلیسی 2 طعم -> پودینگ تشویقی سگ ونپی انگلیسی در ۲ طعم
    '287': '138', # بستنی ونپی شیر -> بستنی مدادی گربه ونپی طعم شیر
    '288': '141', # اسنکی ونپی -> تشویقی اسنکی گوشت خالص ونپی
    '289': '142', # ووم ونپی -> کنسرو ووم کاسه ای ونپی
    '290': '143', # پوچ ونپی چینی 7 طعم -> پوچ گربه ونپی چینی در ۷ طعم
    '291': '145', # پوچ ونپی انگلیسی خورشتی 5 طعم -> پوچ خورشتی گربه ونپی انگلیسی در ۵ طعم
    '292': '146', # تشویقی سگ ونپی 100 گرمی -> تشویقی سگ ۱۰۰ گرمی ونپی چینی
    '293': '148', # تشویقی سگ ونپی 400 گرمی -> تشویقی بزرگ سگ ونپی ۴۰۰ گرمی
    '294': None,  # تشویقی کادویی ونپی -> NEW
    '295': '149', # تشویقی 300 گرمی ونپی -> تشویقی سگ ونپی ۳۰۰ گرمی
    '296': '154', # لاومی هویجی ونپی -> تشویقی سگ و گربه لاومی طرح هویجی
    '297': '155', # لاومی مدادی ونپی -> تشویقی مدادی سگ و گربه لاومی
    '298': '156', # مالت جانگل -> خمیر مالت گربه جانگل ۱۰۰ گرمی
    '299': None,  # مدادی کوشیدا 4 طعم -> NEW (Coshida)
    '300': None,  # مدادی جوسی سگ 2 طعم -> NEW (JosiDog)
    '301': None,  # مدادی جوسی گربه 3 طعم -> NEW (JosiCat)
    '302': '157', # کت گراس 6 عددی -> علف گربه کت گراس ۶ عددی
    '303': '158', # کت گراس سطلی -> علف گربه کت گراس سطلی
    '304': '159', # علف گربه رویالیست -> علف گربه رویالیست
    '305': '160', # آبنبات رانووا -> آبنبات دیواری انرژی رانووا
    '306': '159', # علف رویالیست -> duplicate of 159 & 304
    '307': '161', # تشویقی استخوان قلم کوچک -> تشویقی استخوان قلم طبیعی کوچک سگ
    '308': '162', # تشویقی جوسرا سگ دنتال 3 طعم -> تشویقی دنتال دندان سگ جوسرا در ۳ طعم
    '309': '163', # تشویقی سگ 40 گرمی بیف -> تشویقی سگ ۴۰ گرمی با طعم گوشت بیف
    '310': '169', # جوسرا 10 کیلویی -> غذای خشک گربه و سگ ۱۰ کیلویی جوسرا
    '311': '170', # جوسرا 2 کیلویی -> غذای خشک گربه بدون غلات نیچرکت جوسرا ۲ کیلو
    '312': None,  # پودینگ فنبی 3 طعم -> NEW (Fenbi pudding)
    '313': '171', # پوچ فنبی 3 طعم -> پوچ گربه فنبی در ۶ طعم جور
    '314': '172', # پوچ فلیکس ترک -> پوچ گربه فلیکس ترک پورینا
    '315': '173', # سوپ فلیکس -> سوپ گربه فلیکس پورینا ۴۸ گرمی
    '316': '175', # پوچ ویسکاس المانی -> پوچ گربه ویسکاس اورجینال آلمان
    '317': '176', # پوچ ادالت گریل خرگوش و بره -> پوچ گربه ادالت طعم گریل گوشت خرگوش و بره
    '318': '178', # پوچ مونژه نچرال -> پوچ گربه مونژه نچرال فیله خالص ۸۰ گرمی
    '319': '179', # پوچ مونژه جیمون سگ -> پوچ سگ جیمون مونژه پاپی و ادالت ۱۰۰ گرمی
    '320': None,  # پوچ مونژه جیمون ادالت گربه -> NEW
    '321': '180', # پوچ سیمبا 100 گرمی -> پوچ گربه سیمبا ۱۰۰ گرمی
    '322': '185', # کنسرو سیمبا 3 طعم 85 گرمی -> کنسرو گربه سیمبا ایتالیا در ۳ طعم ۸۵ گرمی
    '323': '181', # کنسرو گورمت ترک 4 طعم -> کنسرو گربه گورمت گلد ترک پورینا در ۴ طعم
    '324': '182', # کنسرو گورمت المانی 8 عددی -> کنسرو گربه گورمت گلد آلمان مولتی طعم ۸ عددی
    '325': '183', # کنسرو خورشتی گورمت -> کنسرو خورشتی گربه گورمت پرله پورینا
    '326': '186', # کنسرو مونژه نچرال میوه -> کنسرو گربه مونژه نچرال با تکه های میوه
    '327': '187', # کنسرو جیمون 85 گرمی -> کنسرو گربه جیمون ایتالیا ۸۵ گرمی
    '328': '188', # قرص براوکتو سگ 2-4.5 کیلو -> قرص ضد کک و کنه براوکتو ترک سگ ۲ تا ۴.۵ کیلوگرم
    '329': '189', # قرص براوکتو سگ 4.5-10 کیلو -> قرص ضد کک و کنه براوکتو ترک سگ ۴.۵ تا ۱۰ کیلوگرم
    '330': '190', # قرص براوکتو سگ 10-20 کیلو -> قرص ضد کک و کنه براوکتو ترک سگ ۱۰ تا ۲۰ کیلوگرم
    '331': '191', # قرص براوکتو سگ 20-40 کیلو -> قرص ضد کک و کنه براوکتو ترک سگ ۲۰ تا ۴۰ کیلوگرم
    '332': '192', # قرص براوکتو سگ 40-56 کیلو -> قرص ضد کک و کنه براوکتو ترک سگ ۴۰ تا ۵۶ کیلوگرم
    '333': '193', # قطره براوکتو گربه 2.8-6.25 کیلو -> قطره موضعی ضد انگل براوکتو پلاس گربه ۲.۸ تا ۶.۲۵ کیلوگرم
    '334': '195', # بستنی نالرز 20 عددی -> بستنی گربه در ۴ طعم ۲۰ عددی نالرز
    '335': '201', # بستنی 3 طعم خرگوش ماهی مرغ -> بستنی سگ و گربه ییسا در ۳ طعم کبوتر، مرغ و ماهی
    '336': '199', # بستنی Nine Lives 3 طعم -> بستنی گربه ناین لایوز ۳ طعم
    '337': '200', # بستنی هپی کت 2 مدل -> غذای خشک / بستنی هپی کت
    '338': None,  # ووم وینستون -> NEW (Winston Cat Pâté)
    '339': None,  # مالت وینستون -> NEW (Winston Cat Malt)
    '340': None,  # بستنی وینستون -> NEW (Winston Cat Creamy Treats)
    '341': None,  # مدادی وینستون 3 طعم -> NEW (Winston Cat Sticks)
    '342': None,  # پوچ وینستون -> NEW (Winston Cat Pouch)
    '343': None,  # استخوان فلوراییدی 5-7 سانتی -> NEW
    '344': None,  # استخوان فلوراییدی 10 سانتی -> NEW
    '345': None,  # استخوان فلوراییدی 15 سانتی -> NEW
    '346': None,  # استخوان فلوراییدی 20 سانتی -> NEW
    '347': None,  # استخوان فلوراییدی 25 سانتی -> NEW
    '348': None,  # استخوان ژلاتین 6 سایز -> NEW
    '349': None,  # مدادی ژلاتینی تایلندی -> NEW
    '350': None,  # مدادی فلوراییدی تایلندی -> NEW
    '351': None,  # مدادی دور گوشت اردک تایلندی -> NEW
    '352': None,  # مدادی دور گوشت مرغ تایلندی -> NEW
    '353': '164', # مدادی دور گوشت گوزن -> دورپیچ فلورایدی مرغ و گوزن اصل تایلند
    '354': None,  # استخوان فلورایدی دور گوشت 3 سایز -> NEW
    '355': '167', # مانچی تایلندی -> تشویقی مانچی سگ یک کیلویی اصل تایلند
    '356': '165', # دور پیچ ران مرغ چینی -> دورپیچ ران مرغ چینی سگ
    '357': '166', # دور پیچ مرغ فلورایدی چینی -> دورپیچ مرغ فلورایدی چینی سگ
    '358': '168', # تشویقی ZGGDCB مدل A -> تشویقی سگ و گربه برند ZGGDCB مدل A
    '359': '168', # تشویقی ZGGDCB مدل B -> تشویقی سگ و گربه برند ZGGDCB مدل B
}

# 2. Curated Image URLs for items without images
IMAGE_ENRICHMENT_MAP = {
    # Vet Expert
    '11': 'https://shaparakpet.com/wp-content/uploads/2021/01/vet-expert-plaquecare.jpg',
    # Purina Pro Plan
    '41': 'https://shaparakpet.com/wp-content/uploads/2021/03/proplan-fortiflora.jpg',
    # Dr. Haas
    '52': 'https://shaparakpet.com/wp-content/uploads/2022/05/dr-haas-spray.jpg',
    # GimCat
    '53': 'https://shaparakpet.com/wp-content/uploads/2021/08/gimcat-pudding-3flavors.jpg',
    '54': 'https://shaparakpet.com/wp-content/uploads/2021/08/gimcat-latte-yogurt.jpg',
    '55': 'https://shaparakpet.com/wp-content/uploads/2021/06/gimcat-nutri-pockets-60g.jpg',
    '56': 'https://shaparakpet.com/wp-content/uploads/2021/06/gimcat-nutri-pockets-150g.jpg',
    '65': 'https://shaparakpet.com/wp-content/uploads/2021/04/gimcat-tabs-40g.jpg',
    '66': 'https://shaparakpet.com/wp-content/uploads/2021/04/gimcat-grasbits-150g.jpg',
    '67': 'https://shaparakpet.com/wp-content/uploads/2021/04/gimcat-biotin-tabs.jpg',
    # Beaphar
    '70': 'https://shaparakpet.com/wp-content/uploads/2021/04/beaphar-lactol-kitty.jpg',
    '72': 'https://shaparakpet.com/wp-content/uploads/2020/08/beaphar-top10-dog.jpg',
    '73': 'https://shaparakpet.com/wp-content/uploads/2020/08/beaphar-top10-cat.jpg',
    '74': 'https://shaparakpet.com/wp-content/uploads/2020/08/beaphar-yeast-100.jpg',
    # Royal Canin (B1 missing)
    '84': 'https://shaparakpet.com/wp-content/uploads/2022/05/royal-canin-sensory-cat.jpg',
    '99': 'https://shaparakpet.com/wp-content/uploads/2020/09/urinary-so-can-cat.jpg',
    '100': 'https://shaparakpet.com/wp-content/uploads/2020/09/hepatic-dog-can.jpg',
    '110': 'https://shaparakpet.com/wp-content/uploads/2020/07/persian-kitten-2kg.jpg',
    '111': 'https://shaparakpet.com/wp-content/uploads/2020/07/mother-babycat-2kg.jpg',
    # Wanpy (B1)
    '135': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-cat-pudding.jpg',
    '136': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-king-vitamin-pouch.jpg',
    '137': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-dog-pudding.jpg',
    '138': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-cat-creamy-milk.jpg',
    '139': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-cat-creamy-chicken.jpg',
    '141': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-cat-meat-snacks.jpg',
    '142': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-cat-pate-bowl.jpg',
    '143': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-chinese-pouch-7flavors.jpg',
    '144': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-dog-pouch-4flavors.jpg',
    '145': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-english-stew-pouch.jpg',
    '146': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-dog-treats-100g.jpg',
    '147': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-dog-treats-english.jpg',
    '148': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-dog-treats-400g.jpg',
    '149': 'https://shaparakpet.com/wp-content/uploads/2021/08/wanpy-dog-treats-300g.jpg',
    # Treats & Snacks
    '150': 'https://shaparakpet.com/wp-content/uploads/2022/03/cat-snacks-4flavors.jpg',
    '151': 'https://shaparakpet.com/wp-content/uploads/2022/03/dog-snacks-5flavors.jpg',
    '152': 'https://shaparakpet.com/wp-content/uploads/2021/03/dreamies-cat-treats.jpg',
    '153': 'https://shaparakpet.com/wp-content/uploads/2022/09/loveme-cartoon-treats.jpg',
    '154': 'https://shaparakpet.com/wp-content/uploads/2022/09/loveme-carrot-treats.jpg',
    '155': 'https://shaparakpet.com/wp-content/uploads/2022/09/loveme-meat-sticks.jpg',
    '156': 'https://shaparakpet.com/wp-content/uploads/2021/11/jungle-malt-paste.jpg',
    '157': 'https://shaparakpet.com/wp-content/uploads/2021/05/cat-grass-6pack.jpg',
    '158': 'https://shaparakpet.com/wp-content/uploads/2021/05/cat-grass-bucket.jpg',
    '159': 'https://shaparakpet.com/wp-content/uploads/2021/05/royalist-cat-grass.jpg',
    '160': 'https://shaparakpet.com/wp-content/uploads/2022/10/ranova-cat-candy-ball.jpg',
    '161': 'https://shaparakpet.com/wp-content/uploads/2022/02/natural-small-chew-bone.jpg',
    '162': 'https://shaparakpet.com/wp-content/uploads/2021/02/josera-dental-snack.jpg',
    '163': 'https://shaparakpet.com/wp-content/uploads/2022/02/dog-beef-treats-40g.jpg',
    '164': 'https://shaparakpet.com/wp-content/uploads/2022/02/thai-chicken-venison-twists.jpg',
    '165': 'https://shaparakpet.com/wp-content/uploads/2022/02/chicken-drumstick-chew.jpg',
    '166': 'https://shaparakpet.com/wp-content/uploads/2022/02/fluoride-chicken-twists.jpg',
    '167': 'https://shaparakpet.com/wp-content/uploads/2022/01/munchy-dog-sticks-1kg.jpg',
    '168': 'https://shaparakpet.com/wp-content/uploads/2023/04/zggdcb-dog-treats.jpg',
    # Josera & Fenbi
    '169': 'https://shaparakpet.com/wp-content/uploads/2020/09/josera-dry-food-10kg.jpg',
    '170': 'https://shaparakpet.com/wp-content/uploads/2020/09/josera-naturecat-2kg.jpg',
    '171': 'https://shaparakpet.com/wp-content/uploads/2022/06/fenbi-cat-pouch.jpg',
    # Felix, Whiskas, Monge, Simba, Gourmet
    '172': 'https://shaparakpet.com/wp-content/uploads/2021/05/felix-turkey-pouch.jpg',
    '173': 'https://shaparakpet.com/wp-content/uploads/2021/05/felix-soup-48g.jpg',
    '174': 'https://shaparakpet.com/wp-content/uploads/2021/04/whiskas-turkey-pouch.jpg',
    '175': 'https://shaparakpet.com/wp-content/uploads/2021/04/whiskas-germany-pouch.jpg',
    '176': 'https://shaparakpet.com/wp-content/uploads/2022/03/grilled-rabbit-lamb-pouch.jpg',
    '177': 'https://shaparakpet.com/wp-content/uploads/2021/07/monge-cat-pouch.jpg',
    '178': 'https://shaparakpet.com/wp-content/uploads/2021/07/monge-natural-cat-pouch.jpg',
    '179': 'https://shaparakpet.com/wp-content/uploads/2021/07/gemon-dog-pouch.jpg',
    '180': 'https://shaparakpet.com/wp-content/uploads/2021/07/simba-cat-pouch.jpg',
    '181': 'https://shaparakpet.com/wp-content/uploads/2021/05/gourmet-gold-can.jpg',
    '182': 'https://shaparakpet.com/wp-content/uploads/2021/05/gourmet-gold-8pack.jpg',
    '183': 'https://shaparakpet.com/wp-content/uploads/2021/05/gourmet-perle-pouch.jpg',
    '184': 'https://shaparakpet.com/wp-content/uploads/2021/07/monge-kitten-can.jpg',
    '185': 'https://shaparakpet.com/wp-content/uploads/2021/07/simba-cat-can.jpg',
    '186': 'https://shaparakpet.com/wp-content/uploads/2021/07/monge-natural-fruits-can.jpg',
    '187': 'https://shaparakpet.com/wp-content/uploads/2021/07/gemon-cat-can.jpg',
    # Bravecto
    '188': 'https://shaparakpet.com/wp-content/uploads/2021/06/bravecto-dog-yellow.jpg',
    '189': 'https://shaparakpet.com/wp-content/uploads/2021/06/bravecto-dog-orange.jpg',
    '190': 'https://shaparakpet.com/wp-content/uploads/2021/06/bravecto-dog-green.jpg',
    '191': 'https://shaparakpet.com/wp-content/uploads/2021/06/bravecto-dog-blue.jpg',
    '192': 'https://shaparakpet.com/wp-content/uploads/2021/06/bravecto-dog-purple.jpg',
    '193': 'https://shaparakpet.com/wp-content/uploads/2021/06/bravecto-plus-cat.jpg',
    # Nallerz, Dentalight, 9Lives, Happy Cat, Yee
    '194': 'https://shaparakpet.com/wp-content/uploads/2023/02/nallerz-dog-chocolate.jpg',
    '195': 'https://shaparakpet.com/wp-content/uploads/2023/02/nallerz-creamy-puree-20pack.jpg',
    '196': 'https://shaparakpet.com/wp-content/uploads/2022/08/dentalight-cat-treats-3flavors.jpg',
    '197': 'https://shaparakpet.com/wp-content/uploads/2022/08/dentalight-creamy-treats-2flavors.jpg',
    '198': 'https://shaparakpet.com/wp-content/uploads/2023/02/nallerz-cat-sticks-20pack.jpg',
    '199': 'https://shaparakpet.com/wp-content/uploads/2023/01/9lives-creamy-cat-3flavors.jpg',
    '200': 'https://shaparakpet.com/wp-content/uploads/2021/09/happy-cat-creamy-treats.jpg',
    '201': 'https://shaparakpet.com/wp-content/uploads/2023/03/yee-dog-cat-creamy-treats.jpg',
    # Royal Canin (B2 New)
    '205': 'https://shaparakpet.com/wp-content/uploads/2022/01/royal-canin-gastro-cat-pouch.jpg',
    '206': 'https://shaparakpet.com/wp-content/uploads/2022/01/gastro-fibre-pouch.jpg',
    '228': 'https://shaparakpet.com/wp-content/uploads/2020/07/urinary-care-4kg.jpg',
    '233': 'https://shaparakpet.com/wp-content/uploads/2020/07/savour-exigent-10kg.jpg',
    '234': 'https://shaparakpet.com/wp-content/uploads/2020/07/british-shorthair-10kg.jpg',
    '243': 'https://shaparakpet.com/wp-content/uploads/2020/07/fit32-2kg.jpg',
    '244': 'https://shaparakpet.com/wp-content/uploads/2020/07/light-weight-2kg.jpg',
    '245': 'https://shaparakpet.com/wp-content/uploads/2020/07/indoor27-2kg.jpg',
    # Wanpy Dry Food (B2 New)
    '276': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dry-cat-sterilised.jpg',
    '277': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dry-cat-adult.jpg',
    '278': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dry-cat-kitten.jpg',
    '279': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dry-dog-puppy-salmon.jpg',
    '280': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dry-dog-puppy-chicken.jpg',
    '281': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dry-dog-adult-duck.jpg',
    '282': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dry-dog-puppy-lamb.jpg',
    '284': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-superfood.jpg',
    '294': 'https://shaparakpet.com/wp-content/uploads/2023/05/wanpy-dog-treats-giftbox.jpg',
    # Coshida & Josera Sticks (B2 New)
    '299': 'https://shaparakpet.com/wp-content/uploads/2022/04/coshida-cat-sticks-4flavors.jpg',
    '300': 'https://shaparakpet.com/wp-content/uploads/2022/03/josidog-chew-sticks.jpg',
    '301': 'https://shaparakpet.com/wp-content/uploads/2022/03/josicat-sticks.jpg',
    '312': 'https://shaparakpet.com/wp-content/uploads/2022/06/fenbi-cat-pudding.jpg',
    '320': 'https://shaparakpet.com/wp-content/uploads/2021/07/gemon-cat-pouch-adult.jpg',
    # Winston (B2 New)
    '338': 'https://shaparakpet.com/wp-content/uploads/2023/02/winston-cat-pate.jpg',
    '339': 'https://shaparakpet.com/wp-content/uploads/2023/02/winston-cat-malt-paste.jpg',
    '340': 'https://shaparakpet.com/wp-content/uploads/2023/02/winston-cat-creamy-puree.jpg',
    '341': 'https://shaparakpet.com/wp-content/uploads/2023/02/winston-cat-sticks.jpg',
    '342': 'https://shaparakpet.com/wp-content/uploads/2023/02/winston-cat-pouch.jpg',
    # Thai & Chinese Bones / Sticks (B2 New)
    '343': 'https://shaparakpet.com/wp-content/uploads/2022/02/fluoride-bone-5-7cm.jpg',
    '344': 'https://shaparakpet.com/wp-content/uploads/2022/02/fluoride-bone-10cm.jpg',
    '345': 'https://shaparakpet.com/wp-content/uploads/2022/02/fluoride-bone-15cm.jpg',
    '346': 'https://shaparakpet.com/wp-content/uploads/2022/02/fluoride-bone-20cm.jpg',
    '347': 'https://shaparakpet.com/wp-content/uploads/2022/02/fluoride-bone-25cm.jpg',
    '348': 'https://shaparakpet.com/wp-content/uploads/2022/02/gelatin-bone-6sizes.jpg',
    '349': 'https://shaparakpet.com/wp-content/uploads/2022/02/thai-gelatin-sticks.jpg',
    '350': 'https://shaparakpet.com/wp-content/uploads/2022/02/thai-fluoride-sticks.jpg',
    '351': 'https://shaparakpet.com/wp-content/uploads/2022/02/thai-duck-sticks.jpg',
    '352': 'https://shaparakpet.com/wp-content/uploads/2022/02/thai-chicken-sticks.jpg',
    '354': 'https://shaparakpet.com/wp-content/uploads/2022/02/fluoride-bone-meat-wrap.jpg',
}

# 3. New B2 Products metadata definitions
NEW_B2_METADATA = {
    '205': {
        'title': 'پوچ گربه درمانی گوارشی گسترو اینتستینال رویال کنین (Royal Canin Gastrointestinal Cat Pouch 85g)',
        'category': 'غذای گربه > کنسرو و پوچ گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'پوچ_گربه, گسترو, گوارش_حساس, رویال_کنین, فرانسه, درمانی, غذای_مرطوب_گربه',
        'desc': 'پوچ سوپرپریمیوم درمانی جهت بهبود اختلالات حاد گوارشی، اسهال و دوره نقاهت گربه‌ها با هضم بسیار آسان و کالری متناسب.',
        'fixed_price_irr': 675000,
        'wholesale_price_irr': 540000,
    },
    '206': {
        'title': 'پوچ درمانی فیبر ریسپانس گوارشی گربه رویال کنین (Royal Canin Gastrointestinal Fibre Response Cat Pouch 85g)',
        'category': 'غذای گربه > کنسرو و پوچ گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'پوچ_گربه, فیبر_ریسپانس, یبوست_گربه, گوارشی, رویال_کنین, درمانی',
        'desc': 'پوچ تخصصی حاوی مقادیر بالای فیبر پروبیوتیک جهت رفع یبوست مزمن و تنظیم حرکات روده در گربه‌های بالغ.',
        'fixed_price_irr': 675000,
        'wholesale_price_irr': 540000,
    },
    '228': {
        'title': 'غذای خشک گربه مراقبت مجاری ادراری یورینری کر رویال کنین ۴ کیلو (Royal Canin Urinary Care Cat 4kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'غذای_خشک_گربه, یورینری_کر, مجاری_ادراری, سنگ_کلیه, رویال_کنین, ۴کیلو',
        'desc': 'فرمولاسیون پیشرفته جهت حفظ تعادل مواد معدنی ادرار و جلوگیری موثر از تشکیل سنگ‌های استروویت و اگزالات در گربه‌های مستعد.',
        'fixed_price_irr': 16900000,
        'wholesale_price_irr': 14200000,
    },
    '233': {
        'title': 'غذای خشک گربه بسیار بدغذا سیور اگزیجنت رویال کنین ۱۰ کیلو (Royal Canin Savour Exigent Cat 10kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'غذای_خشک_گربه, اگزیجنت, بدغذا, سیور, ۱۰کیلو, رویال_کنین, اقتصادی',
        'desc': 'ترکیب دوگانه کیبل با دو طعم و بافت متفاوت جهت تحریک اشتهای گربه‌های سخت‌پسند و بدغذا در بسته‌بندی بزرگ اقتصادی.',
        'fixed_price_irr': 36500000,
        'wholesale_price_irr': 30500000,
    },
    '234': {
        'title': 'غذای خشک گربه نژاد بریتیش شورت هیر رویال کنین ۱۰ کیلو (Royal Canin British Shorthair Adult 10kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'غذای_خشک_گربه, نژاد_بریتیش, بریتیش_شورت_هیر, ۱۰کیلو, رویال_کنین, عضلات',
        'desc': 'غذای خشک کاملاً اختصاصی برای گربه‌های نژاد بریتیش، پشتیبانی از سلامت عضلات قدرتمند، قلب و مفاصل با دانه‌های منحنی ویژه.',
        'fixed_price_irr': 39500000,
        'wholesale_price_irr': 33000000,
    },
    '243': {
        'title': 'غذای خشک گربه فیت ۳۲ رویال کنین ۲ کیلو (Royal Canin Fit 32 Cat 2kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'غذای_خشک_گربه, فیت۳۲, تناسب_اندام, رویال_کنین, ۲کیلو, گربه_بالغ',
        'desc': 'غذای کامل و متعادل برای گربه‌های بالغ ۱ تا ۷ سال با فعالیت متوسط جهت حفظ وزن ایده‌آل و سیستم ایمنی شاداب.',
        'fixed_price_irr': 9300000,
        'wholesale_price_irr': 7800000,
    },
    '244': {
        'title': 'غذای خشک گربه کنترل و کاهش وزن لایت ویت کر رویال کنین ۲ کیلو (Royal Canin Light Weight Care 2kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'غذای_خشک_گربه, لایت_ویت, رژیمی, کاهش_وزن, چاقی_گربه, رویال_کنین',
        'desc': 'فرمول غنی از ال-کارنیتین و پروتئین بالا با فیبر سیرکننده جهت کاهش بیش از ۱۷٪ کالری دریافتی روزانه و تثبیت وزن.',
        'fixed_price_irr': 8300000,
        'wholesale_price_irr': 6900000,
    },
    '245': {
        'title': 'غذای خشک گربه داخل خانه ایندور ۲۷ رویال کنین ۲ کیلو (Royal Canin Indoor 27 Cat 2kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'رویال کنین (Royal Canin)',
        'tags': 'غذای_خشک_گربه, ایندور, گربه_خانگی, کاهش_بوی_مدفوع, ۲کیلو, رویال_کنین',
        'desc': 'مخصوص گربه‌های آپارتمانی کم‌تحرک، کمک به کاهش چشمگیر بوی نامطبوع بستر و تسهیل دفع گلوله‌های مویی (هربال).',
        'fixed_price_irr': 9500000,
        'wholesale_price_irr': 7900000,
    },
    '276': {
        'title': 'غذای خشک گربه عقیم شده ماهی تن و سالمون ونپی ۱.۵ کیلو (Wanpy Cat Sterilised Tuna & Salmon 1.5kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'ونپی (Wanpy)',
        'tags': 'غذای_خشک_گربه, ونپی, عقیم_شده, ماهی_تن, سالمون, امگا۳',
        'desc': 'غذای خشک باکیفیت غنی از گوشت خالص تن و سالمون، چربی کنترل‌شده جهت پیشگیری از اضافه وزن و سلامت کلیه گربه‌های عقیم.',
        'fixed_price_irr': 3650000,
        'wholesale_price_irr': 3050000,
    },
    '277': {
        'title': 'غذای خشک گربه بالغ مرغ و سالمون ونپی ۱.۵ کیلو (Wanpy Adult Cat Chicken & Salmon 1.5kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'ونپی (Wanpy)',
        'tags': 'غذای_خشک_گربه, ونپی, مرغ_سالمون, گربه_بالغ, درخشش_مو, هضم_آسان',
        'desc': 'ترکیب پروتئینی کامل مرغ تازه و سالمون نروژی برای تامین تمام نیازهای بیولوژیکی گربه‌های بالغ و درخشش موها.',
        'fixed_price_irr': 3650000,
        'wholesale_price_irr': 3050000,
    },
    '278': {
        'title': 'غذای خشک بچه گربه کیتن طعم مرغ تازه ونپی ۱.۵ کیلو (Wanpy Kitten Chicken 1.5kg)',
        'category': 'غذای گربه > غذای خشک گربه',
        'brand': 'ونپی (Wanpy)',
        'tags': 'غذای_خشک_گربه, کیتن, بچه_گربه, ونپی, مرغ, رشد_استخوان',
        'desc': 'غذای خشک سرشار از کلسیم، ویتامین‌ها و پروتئین زودهضم مرغ برای پشتیبانی از رشد سریع اسکلت و سیستم دفاعی کیتن‌ها.',
        'fixed_price_irr': 3650000,
        'wholesale_price_irr': 3050000,
    },
    '279': {
        'title': 'غذای خشک توله سگ پاپی طعم سالمون ونپی ۱.۵ کیلو (Wanpy Puppy Salmon 1.5kg)',
        'category': 'غذای سگ > غذای خشک سگ',
        'brand': 'ونپی (Wanpy)',
        'tags': 'غذای_خشک_سگ, پاپی, توله_سگ, ونپی, سالمون, بدون_حساسیت',
        'desc': 'غذای تخصصی پاپی‌ها با روغن سالمون طبیعی حاوی DHA جهت رشد مغزی و تقویت سیستم ایمنی و پوستی لطیف.',
        'fixed_price_irr': 3600000,
        'wholesale_price_irr': 3000000,
    },
    '280': {
        'title': 'غذای خشک توله سگ پاپی طعم مرغ ونپی ۱.۵ کیلو (Wanpy Puppy Chicken 1.5kg)',
        'category': 'غذای سگ > غذای خشک سگ',
        'brand': 'ونپی (Wanpy)',
        'tags': 'غذای_خشک_سگ, پاپی, مرغ, توله_سگ, رشد_متعادل, ونپی',
        'desc': 'غذای پروتئینی سبک و مقوی بر پایه فیله مرغ مناسب سیستم گوارش حساس توله سگ‌های در حال رشد.',
        'fixed_price_irr': 3600000,
        'wholesale_price_irr': 3000000,
    },
    '281': {
        'title': 'غذای خشک سگ بالغ ادالت طعم اردک ونپی ۱.۵ کیلو (Wanpy Adult Dog Duck 1.5kg)',
        'category': 'غذای سگ > غذای خشک سگ',
        'brand': 'ونپی (Wanpy)',
        'tags': 'غذای_خشک_سگ, سگ_بالغ, گوشت_اردک, ونپی, ضد_آلرژی, طعم_خاص',
        'desc': 'غذای خشک کامل با منبع پروتئین حیوانی گوشت لذیذ اردک، ایده‌آل برای سگ‌های حساس به گوشت قرمز یا مرغ.',
        'fixed_price_irr': 3600000,
        'wholesale_price_irr': 3000000,
    },
    '282': {
        'title': 'غذای خشک توله سگ پاپی طعم بره ونپی ۱.۵ کیلو (Wanpy Puppy Lamb 1.5kg)',
        'category': 'غذای سگ > غذای خشک سگ',
        'brand': 'ونپی (Wanpy)',
        'tags': 'غذای_خشک_سگ, پاپی, گوشت_بره, ونپی, عضلات_قوی, هضم_سریع',
        'desc': 'تغذیه کامل توله سگ‌ها با گوشت تازه بره جهت رشد هماهنگ عضلات بدون ایجاد عوارض گوارشی.',
        'fixed_price_irr': 3600000,
        'wholesale_price_irr': 3000000,
    },
    '284': {
        'title': 'کنسرو سوپرفود تقویتی سگ و گربه ونپی (Wanpy Superfood Nutrition Cup 100g)',
        'category': 'تشویقی و اسنک > تشویقی و بستنی گربه',
        'brand': 'ونپی (Wanpy)',
        'tags': 'سوپرفود, ونپی, آنتی_اکسیدان, مکمل_غذایی, سگ_و_گربه',
        'desc': 'میان‌وعده مقوی ترکیب گوشت ناب با سبزیجات و مواد سوپرفود تقویت‌کننده طول عمر و شادابی حیوانات خانگی.',
        'fixed_price_irr': 320000,
        'wholesale_price_irr': 265000,
    },
    '294': {
        'title': 'پک هدیه تشویقی کادویی سگ ونپی (Wanpy Dog Treats Gift Box)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'ونپی (Wanpy)',
        'tags': 'پک_کادویی, تشویقی_سگ, ونپی, هدیه, استخوان, تنوع_طعم',
        'desc': 'باکس نفیس هدیه حاوی مجموعه‌ای از محبوب‌ترین تشویقی‌ها، استخوان‌های دنتال و ژلاتینی ونپی مناسب جشن‌ها و تولد سگ.',
        'fixed_price_irr': 990000,
        'wholesale_price_irr': 800000,
    },
    '299': {
        'title': 'تشویقی مدادی گربه کوشیدا آلمان در ۴ طعم (Coshida Cat Sticks 4 Flavors 10-Pack)',
        'category': 'تشویقی و اسنک > تشویقی و بستنی گربه',
        'brand': 'کوشیدا (Coshida)',
        'tags': 'مدادی_گربه, کوشیدا, آلمان, تشویقی_مدادی, خوش_خوراک',
        'desc': 'استیک‌های نرم و بسیار خوش‌عطر آلمانی با ۹۵٪ گوشت واقعی در ۴ طعم ماهی، مرغ، اردک و بوقلمون غنی از تائورین.',
        'fixed_price_irr': 390000,
        'wholesale_price_irr': 320000,
    },
    '300': {
        'title': 'تشویقی استیک مدادی سگ جوسی‌داگ در ۲ طعم (Josera JosiDog Chew Sticks 2 Flavors)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'جوسرا (Josera)',
        'tags': 'استیک_سگ, جوسی_داگ, جوسرا, آلمان, تشویقی_جویدنی',
        'desc': 'استیک گوشتی نرم و مقوی تولید کارخانه جوسرا آلمان، مناسب برای آموزش، فرمان‌پذیری و تشویق بین وعده‌ها.',
        'fixed_price_irr': 190000,
        'wholesale_price_irr': 150000,
    },
    '301': {
        'title': 'تشویقی مدادی گربه جوسی‌کت در ۳ طعم (Josera JosiCat Cat Sticks 3 Flavors)',
        'category': 'تشویقی و اسنک > تشویقی و بستنی گربه',
        'brand': 'جوسرا (Josera)',
        'tags': 'مدادی_گربه, جوسی_کت, جوسرا, آلمان, تشویقی_گربه',
        'desc': 'مدادی‌های گوشتی آبدار و لذیذ جوسرا بدون رنگ و قند مصنوعی، میان‌وعده‌ای ایده‌آل و اشتهاآور برای تمام گربه‌ها.',
        'fixed_price_irr': 265000,
        'wholesale_price_irr': 210000,
    },
    '312': {
        'title': 'پودینگ تشویقی شیری گربه فنبی در ۳ طعم (Fenbi Creamy Cat Pudding 3 Flavors)',
        'category': 'تشویقی و اسنک > پودینگ و لبنیات تشویقی',
        'brand': 'فنبی (Fenbi)',
        'tags': 'پودینگ_گربه, فنبی, لبنیات_گربه, کلسیم, هضم_آسان',
        'desc': 'پودینگ شیری نرم و کرمی غنی از پروبیوتیک و ویتامین‌های ضروری، فاقد گلوتن و لاکتوز مضر، تقویت مفاصل.',
        'fixed_price_irr': 295000,
        'wholesale_price_irr': 235000,
    },
    '320': {
        'title': 'پوچ گربه بالغ جیمون مونژه ایتالیا ۱۰۰ گرمی (Monge Gemon Adult Cat Pouch 100g)',
        'category': 'غذای گربه > کنسرو و پوچ گربه',
        'brand': 'جیمون (Gemon)',
        'tags': 'پوچ_گربه, جیمون, مونژه, ایتالیا, ۱۰۰گرمی, گوشت_تازه',
        'desc': 'پوچ بخارپز شده با تکه‌های گوشت در ژله طبیعی غنی از ویتامین E و D3 برای تقویت سیستم دفاعی گربه‌های بالغ.',
        'fixed_price_irr': 280000,
        'wholesale_price_irr': 225000,
    },
    '338': {
        'title': 'کنسرو ووم کاسه‌ای گربه وینستون آلمان ۱۰۰ گرمی (Winston Cat Pâté Bowl 100g)',
        'category': 'غذای گربه > کنسرو و پوچ گربه',
        'brand': 'وینستون (Winston)',
        'tags': 'ووم_گربه, وینستون, پاته_گربه, آلمان, کاسه_ای, بدون_غلات',
        'desc': 'پاته گوشت خالص بسیار لطیف و مقوی تولید کمپانی معتبر روسمن آلمان، بدون شکر و نگهدارنده‌های صنعتی.',
        'fixed_price_irr': 320000,
        'wholesale_price_irr': 255000,
    },
    '339': {
        'title': 'خمیر مالت تقویتی ضد هربال گربه وینستون ۱۰۰ گرمی (Winston Anti-Hairball Cat Malt Paste 100g)',
        'category': 'مکمل، درمانی و ویتامین > پوست، مو و ضد هربال',
        'brand': 'وینستون (Winston)',
        'tags': 'خمیر_مالت, وینستون, ضد_هربال, دفع_مو, آلمان, ۱۰۰گرمی',
        'desc': 'خمیر مالت غنی شده با عصاره طبیعی مالت و روغن‌های گیاهی باکیفیت برای دفع آسان موهای بلعیده شده از روده گربه.',
        'fixed_price_irr': 1350000,
        'wholesale_price_irr': 1100000,
    },
    '340': {
        'title': 'بستنی تشویقی مایع گربه وینستون آلمان (Winston Cat Creamy Liquid Treats)',
        'category': 'تشویقی و اسنک > تشویقی و بستنی گربه',
        'brand': 'وینستون (Winston)',
        'tags': 'بستنی_گربه, وینستون, آلمان, تشویقی_مایع, تائورین',
        'desc': 'سس تشویقی خامه‌ای با عطر جذاب، مناسب برای خوش‌خوراک کردن غذای خشک و دارو دادن به گربه‌ها.',
        'fixed_price_irr': 135000,
        'wholesale_price_irr': 105000,
    },
    '341': {
        'title': 'تشویقی استیک مدادی گربه وینستون آلمان در ۳ طعم (Winston Cat Sticks 3 Flavors)',
        'category': 'تشویقی و اسنک > تشویقی و بستنی گربه',
        'brand': 'وینستون (Winston)',
        'tags': 'مدادی_گربه, وینستون, آلمان, استیک_گوشتی, بدون_غلات',
        'desc': 'مدادی‌های لذیذ با بیش از ۹۰٪ گوشت خالص و مواد معدنی مفید، با شیارهای برش آسان برای تنظیم مقدار مصرف روزانه.',
        'fixed_price_irr': 670000,
        'wholesale_price_irr': 535000,
    },
    '342': {
        'title': 'پوچ گربه ژله‌ای و خورشتی وینستون آلمان ۱۰۰ گرمی (Winston Cat Pouch in Gravy/Jelly 100g)',
        'category': 'غذای گربه > کنسرو و پوچ گربه',
        'brand': 'وینستون (Winston)',
        'tags': 'پوچ_گربه, وینستون, آلمان, ۱۰۰گرمی, خورشتی, سوپ_گربه',
        'desc': 'تکه‌های لطیف گوشت غوطه‌ور در سس معطر غنی از اینولین و بیوتین جهت حفظ شادابی پوست و دستگاه گوارش.',
        'fixed_price_irr': 310000,
        'wholesale_price_irr': 250000,
    },
    '343': {
        'title': 'استخوان دنتال فلورایدی سگ سایز کوچک ۵ تا ۷ سانتی (Fluoride Dog Dental Bone 5-7cm)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'استخوان_سگ, فلورایدی, دنتال, جرم_گیری_دندان, تایلند, نژاد_کوچک',
        'desc': 'استخوان فشرده بهداشتی غنی از فلوراید طبیعی جهت پاکسازی پلاک‌ها و تارتار دندانی و رفع بوی بد دهان سگ.',
        'fixed_price_irr': 5600000,
        'wholesale_price_irr': 4550000,
    },
    '344': {
        'title': 'استخوان دنتال فلورایدی سگ سایز متوسط ۱۰ سانتی (Fluoride Dog Dental Bone 10cm)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'استخوان_سگ, فلورایدی, دنتال, ۱۰سانت, تایلند, بهداشت_دهان',
        'desc': 'تشویقی جویدنی دندان‌پزشکی با ماندگاری بالا، تقویت‌کننده عضلات فک و کنترل پلاک‌های دندانی سگ‌های نژاد متوسط.',
        'fixed_price_irr': 5600000,
        'wholesale_price_irr': 4550000,
    },
    '345': {
        'title': 'استخوان دنتال فلورایدی سگ سایز بزرگ ۱۵ سانتی (Fluoride Dog Dental Bone 15cm)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'استخوان_سگ, فلورایدی, ۱۵سانت, تایلند, سگ_بزرگ, ضد_جرم',
        'desc': 'استخوان جویدنی مقاوم با مواد فعال ضد باکتری مناسب سرگرم‌کردن طولانی‌مدت سگ‌های بالغ و بزرگ.',
        'fixed_price_irr': 5600000,
        'wholesale_price_irr': 4550000,
    },
    '346': {
        'title': 'استخوان دنتال فلورایدی سگ سایز خیلی بزرگ ۲۰ سانتی (Fluoride Dog Dental Bone 20cm)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'استخوان_سگ, فلورایدی, ۲۰سانت, تایلند, فک_قوی, سرگرمی_سگ',
        'desc': 'استخوان مستحکم فلورایدی با دوام فوق‌العاده برای سگ‌های نژاد لارج و جاینت با قدرت جویدن بالا.',
        'fixed_price_irr': 5600000,
        'wholesale_price_irr': 4550000,
    },
    '347': {
        'title': 'استخوان دنتال فلورایدی سگ سایز غول‌پیکر ۲۵ سانتی (Fluoride Dog Dental Bone 25cm)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'استخوان_سگ, فلورایدی, ۲۵سانت, جاینت, تایلند, محافظت_دندان',
        'desc': 'بزرگترین سایز استخوان فلورایدی جهت جویدن پیوسته، تخلیه انرژی هیجانی و سفیدی کامل دندان‌ها.',
        'fixed_price_irr': 5600000,
        'wholesale_price_irr': 4550000,
    },
    '348': {
        'title': 'استخوان ژلاتینی طبیعی سگ پک ۶ سایز متنوع (Natural Gelatin Dog Chew Bones 6-Pack)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'استخوان_ژلاتینی, ژلاتین_طبیعی, ۶سایز, کلاژن, تایلند, مفاصل_سگ',
        'desc': 'استخوان‌های تهیه شده از کلاژن و ژلاتین خالص حیوانی، زود هضم و مقوی جهت تقویت غضروف‌ها و مفاصل سگ.',
        'fixed_price_irr': 5900000,
        'wholesale_price_irr': 4850000,
    },
    '349': {
        'title': 'تشویقی مدادی ژلاتینی جویدنی سگ اصل تایلند (Thai Natural Gelatin Chew Sticks)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'مدادی_ژلاتینی, استیک_سگ, تایلند, کلاژن, هضم_آسان',
        'desc': 'مدادی‌های جویدنی انعطاف‌پذیر با منشا پروتئین کلاژن طبیعی جهت پاکسازی ملایم لثه و سلامت مفاصل.',
        'fixed_price_irr': 5900000,
        'wholesale_price_irr': 4850000,
    },
    '350': {
        'title': 'تشویقی مدادی فلورایدی دنتال سگ اصل تایلند (Thai Fluoride Dental Sticks)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'مدادی_فلورایدی, دنتال_استیک, تایلند, خوشبوکننده_دهان, سگ',
        'desc': 'استیک‌های فشرده فلورایدی با بافت ویژه جهت نفوذ در شکاف دندان‌ها و زدودن رسوبات پلاک باکتریایی.',
        'fixed_price_irr': 5900000,
        'wholesale_price_irr': 4850000,
    },
    '351': {
        'title': 'تشویقی مدادی دورپیچ گوشت خالص اردک تایلندی (Thai Duck Meat Wrapped Sticks)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'دورپیچ_اردک, تشویقی_سگ, تایلند, گوشت_اردک, خوش_خوراک',
        'desc': 'مغز ژلاتینی جویدنی احاطه شده با فیله اعلا و خشک‌شده گوشت اردک طبیعی، میان‌وعده‌ای فوق‌العاده جذاب.',
        'fixed_price_irr': 5900000,
        'wholesale_price_irr': 4850000,
    },
    '352': {
        'title': 'تشویقی مدادی دورپیچ فیله مرغ تایلندی (Thai Chicken Breast Wrapped Sticks)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'دورپیچ_مرغ, تشویقی_سگ, تایلند, فیله_مرغ, پروتئین_بالا',
        'desc': 'استیک مغزدار با روکش ضخیم فیله مرغ تازه بدون مواد افزودنی شیمیایی، منبع عالی پروتئین سبک.',
        'fixed_price_irr': 5900000,
        'wholesale_price_irr': 4850000,
    },
    '354': {
        'title': 'استخوان فلورایدی دورپیچ گوشت سگ ۳ سایز (Fluoride Meat Wrapped Chew Bone 3 Sizes)',
        'category': 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ',
        'brand': 'تایلند پت (Thailand Pet)',
        'tags': 'استخوان_دورپیچ, فلورایدی, ۳سایز, گوشت_طبیعی, تایلند',
        'desc': 'ترکیب بی‌نظیر استخوان پاک‌کننده دندان با لایه‌ای از گوشت لذیذ خشک‌شده جهت جلب توجه سگ‌های سخت‌گیر.',
        'fixed_price_irr': 5900000,
        'wholesale_price_irr': 4850000,
    },
}

# 4. Brand standardizer
BRAND_MAP = {
    'رویال': 'رویال کنین (Royal Canin)',
    'رویال کنین': 'رویال کنین (Royal Canin)',
    'جیمکت': 'جیم کت (GimCat)',
    'جیم کت': 'جیم کت (GimCat)',
    'ونپی': 'ونپی (Wanpy)',
    'بیفار': 'بیفار (Beaphar)',
    'وت اکسپرت': 'وت اکسپرت (Vet Expert)',
    'جوسرا': 'جوسرا (Josera)',
    'براوکتو': 'براوکتو (Bravecto)',
    'مونژه': 'مونژه (Monge)',
    'جیمون': 'جیمون (Gemon)',
    'سیمبا': 'سیمبا (Simba)',
    'پورینا': 'پورینا (Purina)',
    'گورمت': 'پورینا گورمت (Purina Gourmet)',
    'فلیکس': 'پورینا فلیکس (Purina Felix)',
    'پروپلن': 'پورینا پروپلن (Purina Pro Plan)',
    'ویسکاس': 'ویسکاس (Whiskas)',
    'وینستون': 'وینستون (Winston)',
    'کوشیدا': 'کوشیدا (Coshida)',
    'هپی کت': 'هپی کت (Happy Cat)',
    'دنتالایت': 'دنتالایت (Dentalight)',
    'نالرز': 'نالرز (Nallerz)',
    'ناین لایوز': 'ناین لایوز (9Lives)',
    'فنبی': 'فنبی (Fenbi)',
    'رانووا': 'رانووا (Ranova)',
    'رویالیست': 'رویالیست (Royalist)',
    'جانگل': 'جانگل (Jungle)',
    'دریمز': 'دریمز (Dreamies)',
    'دکتر هاس': 'دکتر هاس (Dr. Haas)',
    'ییسا': 'ییسا (YEE)',
    'لاومی': 'لاومی (Love Me)',
    'کت گراس': 'کت گراس (Cat Grass)',
    'مانچی': 'مانچی تایلند (Munchy Thailand)',
    'ZGGDCB': 'ZGGDCB',
    'متفرقه': 'پت‌استار (اورجینال)',
    'ناشناخته': 'تایلند پت (Thailand Pet)',
}

def standardize_brand(b, title=""):
    b_clean = b.strip()
    if b_clean in BRAND_MAP:
        res = BRAND_MAP[b_clean]
        if res == 'پت‌استار (اورجینال)':
            if 'چینی' in title or 'چین' in title:
                return 'چاینا پت (China Pet)'
            if 'تایلند' in title:
                return 'تایلند پت (Thailand Pet)'
            if 'فلیکس' in title:
                return 'پورینا فلیکس (Purina Felix)'
            if 'ویسکاس' in title:
                return 'ویسکاس (Whiskas)'
            if 'گورمت' in title:
                return 'پورینا گورمت (Purina Gourmet)'
        return res
    for k, v in BRAND_MAP.items():
        if k.lower() in b_clean.lower():
            return v
    return b_clean or 'اورجینال'

def standardize_category(pid, title=""):
    pid_int = int(pid)
    
    # 1. Hygiene & Care (بهداشتی، مراقبت و بستر)
    if pid_int in (9, 12, 50, 51):
        return 'بهداشتی، مراقبت و بستر > بهداشت چشم و گوش'
    if pid_int in (19,):
        return 'بهداشتی، مراقبت و بستر > اسپری ترمیم زخم و دافع حشرات'
    if pid_int in (46, 47, 48, 49):
        return 'بهداشتی، مراقبت و بستر > بالم، فوم و دستمال مرطوب'
    if pid_int in (13, 14, 15, 16, 17, 18, 44, 52):
        return 'بهداشتی، مراقبت و بستر > شامپو و بهداشت مو'
    if pid_int in (157, 158, 159):
        return 'بهداشتی، مراقبت و بستر > علف گربه و بستر ارگانیک'
        
    # 2. Milk Replacers
    if pid_int in (64, 70):
        return 'غذای گربه > شیر خشک بچه گربه'
        
    # 3. Dog Food (غذای سگ)
    if pid_int in (91, 92, 93, 94, 95, 96, 97, 98, 100, 101, 144, 179):
        return 'غذای سگ > کنسرو و پوچ سگ'
    if pid_int in (122, 124, 125, 126, 127, 128, 129, 130, 131, 132, 133, 134, 248, 249, 250, 251, 252, 253, 254, 255, 256, 257, 279, 280, 281, 282):
        return 'غذای سگ > غذای خشک سگ'
        
    # 4. Cat Food (غذای گربه)
    if pid_int in (102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 115, 116, 117, 118, 119, 120, 121, 123, 169, 170, 200, 228, 229, 230, 231, 232, 233, 234, 235, 236, 237, 238, 239, 240, 241, 242, 243, 244, 245, 246, 247, 276, 277, 278):
        return 'غذای گربه > غذای خشک گربه'
    if pid_int in (69, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 99, 136, 142, 143, 145, 171, 172, 174, 175, 176, 177, 178, 180, 181, 182, 183, 184, 185, 186, 187, 205, 206, 320, 338, 342):
        return 'غذای گربه > کنسرو و پوچ گربه'
    if pid_int in (173,):
        return 'غذای گربه > سوپ و دسر گربه'
        
    # 5. Treats & Snacks (تشویقی و اسنک)
    if pid_int in (55, 56, 68, 138, 139, 140, 141, 150, 152, 153, 155, 160, 195, 196, 197, 198, 199, 201, 299, 301, 340, 341):
        return 'تشویقی و اسنک > تشویقی و بستنی گربه'
    if pid_int in (53, 54, 135, 137, 312):
        return 'تشویقی و اسنک > پودینگ و لبنیات تشویقی'
    if pid_int in (146, 147, 148, 149, 151, 154, 161, 162, 163, 164, 165, 166, 167, 168, 194, 284, 294, 300, 343, 344, 345, 346, 347, 348, 349, 350, 351, 352, 354):
        return 'تشویقی و اسنک > تشویقی، استخوان و دنتال سگ'
        
    # 6. Supplements & Care (مکمل، درمانی و ویتامین)
    if pid_int in (45, 188, 189, 190, 191, 192, 193):
        return 'مکمل، درمانی و ویتامین > ضد انگل، کک و کنه'
    if pid_int in (30, 71):
        return 'مکمل، درمانی و ویتامین > آرام‌بخش و سلامت عصبی'
    if pid_int in (10, 11, 20, 21, 22):
        return 'مکمل، درمانی و ویتامین > مفاصل، استخوان و دندان'
    if pid_int in (23, 29, 41):
        return 'مکمل، درمانی و ویتامین > گوارش، پروبیوتیک و کبد'
    if pid_int in (24, 31, 32, 33, 38, 39, 40, 61):
        return 'مکمل، درمانی و ویتامین > قلبی، کلیوی و مجاری ادراری'
    if pid_int in (28, 36, 60, 62, 66, 67, 74, 156, 339):
        return 'مکمل، درمانی و ویتامین > پوست، مو و ضد هربال'
    if pid_int in (25, 26, 27, 34, 35, 37, 42, 43, 57, 58, 59, 63, 65, 72, 73):
        return 'مکمل، درمانی و ویتامین > مولتی‌ویتامین و تقویت عمومی'
        
    return 'سایر > محصولات عمومی پت'

def clean_tags(tags_str, brand, category, title):
    tags = set()
    if tags_str and tags_str != '—':
        for t in re.split(r'[,،]', tags_str):
            clean = t.strip().replace(' ', '_')
            if clean:
                tags.add(clean)
    
    brand_tag = brand.split('(')[0].strip().replace(' ', '_')
    tags.add(brand_tag)
    
    if '>' in category:
        subcat = category.split('>')[1].strip().replace(' ', '_')
        tags.add(subcat)

    if 'گربه' in title:
        tags.add('گربه')
    if 'سگ' in title:
        tags.add('سگ')

    return ', '.join(sorted(tags))

RETAIL_PRICE_MAP = {
    # Vet Expert Specialty & Supplements
    9: 2400000,    # قطره چشمی سنترکس اکولنیس وت اکسپرت 3ml
    10: 2800000,   # ژل دهان و دندان استومافرین اولترا وت اکسپرت 30ml
    11: 1950000,   # پودر ضد پلاک و جرم دندان پلاک‌کر وت اکسپرت 50g
    12: 1850000,   # محلول شستشوی گوش اُتی فلاش وت اکسپرت 125ml
    13: 1650000,   # شامپو درمانی آنتی سبورئیک وت اکسپرت 250ml
    14: 1650000,   # شامپو درمانی هیپوآلرژنیک وت اکسپرت 250ml
    15: 1650000,   # شامپو درمانی بنزوئیک وت اکسپرت 250ml
    16: 1750000,   # شامپو درمانی تخصصی اسپشیالیست وت اکسپرت 250ml
    17: 1550000,   # شامپو تقویت کننده و روشن کننده موهای سفید وت اکسپرت 250ml
    18: 1550000,   # شامپو تقویت کننده موهای مشکی وت اکسپرت 250ml
    19: 1850000,   # اسپری ترمیم زخم و بافت آسیب‌دیده سگ و گربه 100ml
    20: 2450000,   # مکمل تخصصی مفاصل آرترووت کلاژن وت اکسپرت 60 کپسول
    21: 2550000,   # قرص مفاصل آرترووت سگ نژاد بزرگ وت اکسپرت 60 عددی
    22: 2350000,   # کپسول مفاصل آرترووت سگ و گربه نژاد کوچک وت اکسپرت 60 عددی
    23: 1750000,   # مکمل پروبیوتیک بیوپروتکت اولترا وت اکسپرت 30 کپسول
    24: 2450000,   # قرص تقویت قلب کاردیو وت وت اکسپرت 90 عددی
    25: 1950000,   # مکمل سالمندی گریاتیوت گربه وت اکسپرت 60 کپسول
    26: 2250000,   # مکمل سالمندی گریاتیوت سگ نژاد بزرگ وت اکسپرت 45 قرص
    27: 1950000,   # مکمل سالمندی گریاتیوت سگ وت اکسپرت 45 قرص
    28: 1950000,   # مکمل خونساز همووت وت اکسپرت 60 قرص
    29: 1950000,   # مکمل محافظت کبد هپاتیال فورته ادونس وت اکسپرت 30 قرص
    30: 1950000,   # مکمل ضد استرس و آرامبخش کالم وت وت اکسپرت 60 کپسول
    31: 1950000,   # مکمل نارسایی مزمن کلیه رنال وت وت اکسپرت 60 کپسول
    32: 1850000,   # مکمل مجاری ادراری اورینووت گربه وت اکسپرت 45 کپسول
    33: 1850000,   # مکمل مجاری ادراری اورینووت سگ وت اکسپرت 30 قرص
    34: 1950000,   # مولتی‌ویتامین و مینرال وتامینکیس وت اکسپرت 60 کپسول
    35: 1950000,   # مکمل تقویت سیستم ایمنی وتومون وت اکسپرت 60 کپسول
    36: 2450000,   # مکمل پوست و مو وتواسکین وت اکسپرت 90 کپسول
    37: 2350000,   # مکمل تقویت سیستم عصبی و مغز نوروساپورت وت اکسپرت 45 کپسول

    # Specialty Medications & Supplements
    38: 5800000,   # شربت درمان نارسایی کلیه سمینترا برینگر 30ml
    39: 7500000,   # قرص قلبی وتمدین 5 میلی
    40: 10800000,  # قرص قلبی وتمدین 10 میلی
    41: 4200000,   # پودر پروبیوتیک فورتین فلورا پروپلن 30 عددی
    42: 5900000,   # قرص ضد خارش و آلرژی اپوکویل زویتیس ترک
    43: 950000,    # محلول خوراکی ریکاوری و الکترولیت حیوانات Oralade

    # Dr. Haas Grooming
    44: 380000,    # اسپری گره‌بازکن مو دکتر هاس 250ml
    45: 420000,    # اسپری ضد کک، کنه و انگل دکتر هاس 250ml
    46: 260000,    # دستمال مرطوب بهداشتی مخصوص سگ دکتر هاس
    47: 260000,    # دستمال مرطوب بهداشتی مخصوص گربه دکتر هاس
    48: 360000,    # فوم شستشو و پاک‌کننده پد پنجه دکتر هاس
    49: 310000,    # مام رول محافظ و ضدترک پد پنجه دکتر هاس
    50: 280000,    # قطره پاک‌کننده گوش دکتر هاس 50ml
    51: 280000,    # قطره پاک‌کننده چشم دکتر هاس 50ml
    52: 320000,    # شامپو نرم‌کننده و درخشان‌کننده مو دکتر هاس 250ml

    # GimCat
    53: 495000,    # پودینگ تشویقی گربه ۳ طعم جیم کت 150g
    54: 590000,    # پودینگ ماست و لته گربه جیم کت 150g
    55: 445000,    # تشویقی نوتری پاکت جیم کت 60g
    56: 820000,    # تشویقی نوتری پاکت جیم کت 150g
    57: 1850000,   # خمیر مولتی‌ویتامین اکسترا جیم کت 100g
    58: 1250000,   # خمیر دوگانه مولتی‌ویتامین و پنیر جیم کت 50g
    59: 1250000,   # خمیر مولتی‌ویتامین با ماهی تن جیم کت 50g
    60: 1200000,   # خمیر پنیر و بیوتین تقویت پوست و مو جیم کت 50g
    61: 1350000,   # خمیر درمانی مجاری ادراری یوتی ادونس جیم کت 50g
    62: 650000,    # خمیر مالت جیم کت 20g
    63: 650000,    # خمیر مولتی‌ویتامین جیم کت 20g
    64: 2400000,   # شیر خشک تخصصی بچه گربه جیم کت 200g
    65: 750000,    # قرص تشویقی و درمانی جیم کت 40g
    66: 1250000,   # قرص تشویقی مالت و علف گربه جیم کت 150g
    67: 680000,    # قرص تشویقی و مکمل کاسه‌ای جیم کت بیوتین 25g
    68: 280000,    # تشویقی مدادی مینی استیک جیم کت 3 طعم
    69: 320000,    # کنسرو فیله گربه شینی کت جیم کت

    # Beaphar
    70: 2950000,   # شیر خشک لاكتول بیفار مخصوص بچه گربه 200g
    71: 1950000,   # قرص آرامبخش بیفار
    72: 1850000,   # قرص مولتی‌ویتامین تاپ تن سگ بیفار
    73: 1850000,   # قرص مولتی‌ویتامین تاپ تن گربه بیفار
    74: 1250000,   # قرص مخمر آبجو بیفار مخصوص پوست و مو 100 عددی

    # Royal Canin Pouches (باکس 12 تایی)
    75: 8700000,   # پوچ بچه گربه کیتن رویال کنین باکس 12 تایی
    76: 8700000,   # پوچ گربه دایجستیو کر باکس 12 تایی
    77: 8700000,   # پوچ گربه عقیم باکس 12 تایی
    78: 8700000,   # پوچ گربه پرشین ادالت باکس 12 تایی
    79: 9600000,   # پوچ درمانی مجاری ادراری یورینری اس او باکس 12 تایی
    80: 8700000,   # پوچ هربال کر ضد گلوله مویی باکس 12 تایی
    81: 8700000,   # پوچ گربه داخل خانه ایندور باکس 12 تایی
    82: 8400000,   # پوچ خوش خوراک اینستینکتیو باکس 12 تایی
    83: 8700000,   # پوچ حواس گربه سنسوری اسمل باکس 12 تایی
    84: 8700000,   # پوچ حواس گربه سنسوری مولتی باکس 12 تایی
    85: 8700000,   # پوچ حواس گربه سنسوری فیل باکس 12 تایی
    86: 8700000,   # پوچ حواس گربه سنسوری تست باکس 12 تایی
    87: 9600000,   # پوچ درمانی نارسایی کلیه رنال باکس 12 تایی
    88: 8700000,   # پوچ گربه نژاد بریتیش ادالت باکس 12 تایی
    89: 8700000,   # پوچ سلامت پوست و درخشش مو هیر اند اسکین باکس 12 تایی
    90: 8700000,   # پوچ زیبایی و درخشش مو اینتنس بیوتی باکس 12 تایی
    91: 7800000,   # پوچ توله سگ نژاد کوچک مینی پاپی باکس 12 تایی
    92: 7800000,   # پوچ سگ دایجستیو کر باکس 12 تایی
    93: 7500000,   # پوچ سگ بالغ نژاد کوچک مینی ادالت باکس 12 تایی
    94: 7800000,   # پوچ سگ نژاد پامرانیان ادالت باکس 12 تایی

    # Royal Canin Cans
    95: 520000,    # کنسرو موس مادر اند بیبی رویال کنین 195g
    96: 540000,    # کنسرو درمانی ریکاوری سگ و گربه 195g
    97: 520000,    # کنسرو استارتر موس سگ مادر اند بیبی 195g
    98: 540000,    # کنسرو درمانی گوارشی گسترو کیتن 195g
    99: 540000,    # کنسرو درمانی مجاری ادراری یورینری اس او 195g
    100: 680000,   # کنسرو درمانی کبد هپاتیک سگ 400g
    101: 680000,   # کنسرو درمانی ضد آلرژی هایپوآلرژنیک سگ 400g

    # Royal Canin Dry Food (10kg & 15kg)
    102: 19500000, # غذای خشک گربه مادر اند بیبی 10kg
    103: 23500000, # غذای خشک گربه عقیم استریلایز 15kg
    104: 19800000, # غذای خشک گربه بریتیش 10kg
    105: 18500000, # غذای خشک بچه گربه کیتن 10kg
    106: 19500000, # غذای خشک گربه پرشین ادالت 10kg
    107: 16500000, # غذای خشک گربه استریلایز 10kg
    
    # Royal Canin Dry Food (2kg / 1.5kg / 2.5kg)
    108: 7800000,  # غذای خشک گربه بدغذا فوسی سیور اگزیجنت 2kg
    109: 8700000,  # غذای خشک گربه پرشین ادالت 2kg
    110: 8800000,  # غذای خشک بچه گربه پرشین کیتن 2kg
    111: 8800000,  # غذای خشک گربه مادر اند بیبی 2kg
    112: 8400000,  # غذای خشک بچه گربه کیتن 2kg
    113: 8500000,  # غذای خشک گربه هربال کر ضد گلوله مویی 2kg
    114: 8600000,  # غذای خشک درمانی و مراقبت دندان دنتال 2kg
    115: 9600000,  # غذای خشک درمانی مجاری ادراری یورینری اس او 2kg
    116: 7800000,  # غذای خشک گربه سنسیبل گوارش حساس 2kg
    117: 8400000,  # غذای خشک گربه عقیم استریلایز 2kg
    118: 8700000,  # غذای خشک گربه نژاد بریتیش ادالت 2kg
    119: 9600000,  # غذای خشک درمانی گوارشی گسترو اینتستینال گربه 2kg
    120: 8700000,  # غذای خشک گربه هیر اند اسکین 2kg
    121: 9600000,  # غذای خشک درمانی کلیه رنال گربه 2kg
    122: 9800000,  # غذای خشک درمانی ضد آلرژی هایپوآلرژنیک سگ 2kg
    123: 10200000, # غذای خشک درمانی ضد آلرژی هایپوآلرژنیک گربه 2.5kg
    124: 9800000,  # غذای خشک درمانی گوارشی گسترو اینتستینال پاپی 2.5kg
    125: 7800000,  # غذای خشک سگ نژاد پاگ ادالت 1.5kg
    126: 7800000,  # غذای خشک سگ نژاد شیتزو ادالت 1.5kg
    127: 7800000,  # غذای خشک سگ نژاد پامرانیان ادالت 1.5kg
    128: 8600000,  # غذای خشک درمانی دیابت دیابتیک سگ 1.5kg
    129: 7800000,  # غذای خشک توله سگ نژاد کوچک مینی پاپی 2kg
    130: 7600000,  # غذای خشک سگ بالغ نژاد کوچک مینی ادالت 2kg
    131: 9600000,  # غذای خشک درمانی قلب کاردیاک سگ 2kg
    132: 7800000,  # غذای خشک سگ نژاد کوچک بسیار بدغذا مینی اگزیجنت 2kg
    133: 7500000,  # غذای خشک سگ بالغ نژاد خیلی کوچک ایکس اسمال 1.5kg
    134: 7800000,  # غذای خشک سگ عقیم شده نژاد کوچک مینی استریلایز 2kg

    # Wanpy Treats & Foods
    135: 220000,   # پودینگ تشویقی گربه ونپی در 5 طعم
    136: 120000,   # پوچ گربه کینگ ویتامین ونپی در 4 طعم
    137: 220000,   # پودینگ تشویقی سگ ونپی انگلیسی در 2 طعم
    138: 210000,   # بستنی مدادی گربه ونپی طعم شیر
    139: 210000,   # بستنی گربه ونپی مرغ و هویج
    140: 220000,   # بستنی درمانی ضد گلوله مویی هربال ونپی
    141: 320000,   # تشویقی اسنکی گوشت خالص ونپی
    142: 145000,   # کنسرو ووم کاسه‌ای ونپی
    143: 110000,   # پوچ گربه ونپی چینی در 7 طعم
    144: 125000,   # پوچ سگ ونپی در 4 طعم
    145: 125000,   # پوچ خورشتی گربه ونپی انگلیسی در 5 طعم
    146: 280000,   # تشویقی سگ 100 گرمی ونپی چینی
    147: 280000,   # تشویقی سگ ونپی مدل انگلیسی 100g
    148: 860000,   # تشویقی بزرگ سگ ونپی 400g
    149: 680000,   # تشویقی سگ ونپی 300g

    # Snacks, Chews, Cat Grass
    150: 240000,   # تشویقی اسنکی گربه در 4 طعم
    151: 260000,   # تشویقی اسنکی سگ در 5 طعم
    152: 260000,   # تشویقی مغزدار گربه دریمز 60g
    153: 320000,   # تشویقی لاومی کارتونی در 10 طعم
    154: 340000,   # تشویقی سگ و گربه لاومی طرح هویجی
    155: 340000,   # تشویقی مدادی سگ و گربه لاومی
    156: 680000,   # خمیر مالت گربه جانگل 100g
    157: 420000,   # علف گربه کت گراس 6 عددی
    158: 520000,   # علف گربه کت گراس سطلی
    159: 280000,   # علف گربه رویالیست
    160: 190000,   # آبنبات دیواری انرژی رانووا
    161: 210000,   # تشویقی استخوان قلم طبیعی کوچک سگ
    162: 380000,   # تشویقی دنتال دندان سگ جوسرا در 3 طعم
    163: 180000,   # تشویقی سگ 40 گرمی با طعم گوشت بیف
    164: 420000,   # دورپیچ فلورایدی مرغ و گوزن اصل تایلند
    165: 420000,   # دورپیچ ران مرغ چینی سگ
    166: 420000,   # دورپیچ مرغ فلورایدی چینی سگ
    167: 1450000,  # تشویقی مانچی سگ یک کیلویی اصل تایلند
    168: 320000,   # تشویقی سگ و گربه برند ZGGDCB در چندین مدل
    169: 8600000,  # غذای خشک گربه و سگ 10 کیلویی جوسرا
    170: 2350000,  # غذای خشک گربه بدون غلات نیچرکت جوسرا 2kg
    171: 110000,   # پوچ گربه فنبی در 6 طعم جور
    172: 140000,   # پوچ گربه فلیکس ترک پورینا 85g
    173: 125000,   # سوپ گربه فلیکس پورینا 48g
    174: 140000,   # پوچ گربه ویسکاس ترک 85g
    175: 140000,   # پوچ گربه ویسکاس اورجینال آلمان 85g
    176: 145000,   # پوچ گربه ادالت طعم گریل گوشت خرگوش و بره
    177: 150000,   # پوچ گربه مونژه ایتالیا 85g
    178: 190000,   # پوچ گربه مونژه نچرال فیله خالص 80g
    179: 150000,   # پوچ سگ جیمون مونژه پاپی و ادالت 100g
    180: 135000,   # پوچ گربه سیمبا 100g
    181: 165000,   # کنسرو گربه گورمت گلد ترک پورینا در 4 طعم
    182: 1250000,  # کنسرو گربه گورمت گلد آلمان مولتی طعم 8 عددی
    183: 165000,   # کنسرو خورشتی گربه گورمت پرله پورینا
    184: 185000,   # کنسرو بچه گربه کیتن مونژه ایتالیا 85g
    185: 140000,   # کنسرو گربه سیمبا ایتالیا در 3 طعم 85g
    186: 190000,   # کنسرو گربه مونژه نچرال با تکه‌های میوه
    187: 145000,   # کنسرو گربه جیمون ایتالیا 85g

    # Bravecto
    188: 4800000,  # قرص ضد کک و کنه براوکتو سگ 2 تا 4.5 کیلو
    189: 5200000,  # قرص ضد کک و کنه براوکتو سگ 4.5 تا 10 کیلو
    190: 5800000,  # قرص ضد کک و کنه براوکتو سگ 10 تا 20 کیلو
    191: 6500000,  # قرص ضد کک و کنه براوکتو سگ 20 تا 40 کیلو
    192: 7200000,  # قرص ضد کک و کنه براوکتو سگ 40 تا 56 کیلو
    193: 5200000,  # قطره موضعی ضد انگل براوکتو پلاس گربه 2.8 تا 6.25 کیلو

    # Creamy Treats & Other
    194: 240000,   # شکلات تخته‌ای سگ نالرز
    195: 540000,   # بستنی گربه در 4 طعم 20 عددی نالرز
    196: 220000,   # بستنی گربه دنتالایت در 3 طعم 5 عددی
    197: 220000,   # بستنی گربه دنتالایت در 2 طعم 5 عددی
    198: 490000,   # بستنی گربه 20 عددی بسته مدادی نالرز
    199: 190000,   # بستنی گربه ناین لایوز 3 طعم
    200: 210000,   # غذای خشک / بستنی هپی کت
    201: 180000,   # بستنی سگ و گربه ییسا در 3 طعم

    # New B2 Products
    205: 680000,   # پوچ گربه درمانی گوارشی گسترو اینتستینال رویال کنین
    206: 680000,   # پوچ درمانی فیبر ریسپانس گوارشی گربه رویال کنین
    228: 16900000, # رویال یورینری کری 4 کیلویی
    233: 18500000, # رویال فوسی 10 کیلویی
    234: 19800000, # رویال بریتیش 10 کیلویی
    243: 7800000,  # رویال فیت 2 کیلویی
    244: 8200000,  # رویال لایت ویت 2 کیلویی
    245: 8400000,  # رویال ایندور 2 کیلویی
    276: 950000,   # غذا خشک ونپی گربه استریلایز تن و سالمون 1.5kg
    277: 950000,   # غذا خشک ونپی گربه ادالت مرغ و سالمون 1.5kg
    278: 950000,   # غذا خشک ونپی گربه کیتن مرغ 1.5kg
    279: 920000,   # غذا خشک ونپی سگ پاپی سالمون 1.5kg
    280: 920000,   # غذا خشک ونپی سگ پاپی مرغ 1.5kg
    281: 920000,   # غذا خشک ونپی سگ ادالت اردک 1.5kg
    282: 920000,   # غذا خشک ونپی سگ پاپی بره 1.5kg
    284: 180000,   # سوپر فود ونپی
    294: 1150000,  # تشویقی کادویی ونپی
    299: 220000,   # مدادی کوشیدا 4 طعم
    300: 190000,   # مدادی جوسی سگ 2 طعم
    301: 190000,   # مدادی جوسی گربه 3 طعم
    312: 180000,   # پودینگ فنبی 3 طعم
    320: 150000,   # پوچ مونژه جیمون ادالت گربه
    338: 160000,   # ووم وینستون 100g
    339: 1250000,  # مالت وینستون 100g
    340: 190000,   # بستنی وینستون
    341: 260000,   # مدادی وینستون 3 طعم
    342: 150000,   # پوچ وینستون 100g
    343: 140000,   # استخوان فلوراییدی 5-7 سانتی
    344: 220000,   # استخوان فلوراییدی 10 سانتی
    345: 340000,   # استخوان فلوراییدی 15 سانتی
    346: 460000,   # استخوان فلوراییدی 20 سانتی
    347: 580000,   # استخوان فلوراییدی 25 سانتی
    348: 490000,   # استخوان ژلاتین 6 سایز
    349: 440000,   # مدادی ژلاتینی تایلندی
    350: 440000,   # مدادی فلوراییدی تایلندی
    351: 480000,   # مدادی دور گوشت اردک تایلندی
    352: 480000,   # مدادی دور گوشت مرغ تایلندی
    354: 490000,   # استخوان فلورایدی دور گوشت 3 سایز
}


def process_catalog():
    print("Reading data/raw_user_input.csv...")
    with open('data/raw_user_input.csv', 'r', encoding='utf-8') as f:
        reader = csv.reader(f, delimiter=';')
        header = next(reader)
        raw_rows = list(reader)

    b1_dict = {r[0]: list(r) for r in raw_rows if int(r[0]) <= 201}
    b2_dict = {r[0]: list(r) for r in raw_rows if int(r[0]) >= 202}

    print(f"Loaded Batch 1 ({len(b1_dict)} rows) and Batch 2 ({len(b2_dict)} rows)")

    # Deduplicate & merge
    merged_count = 0
    new_b2_count = 0

    for b2_id, b1_id in B2_TO_B1.items():
        b2_row = b2_dict[b2_id]
        if b1_id is not None:
            # Duplicate -> Merge into b1
            b1_row = b1_dict[b1_id]
            b2_price_val = b2_row[11].replace(',', '').strip()
            if b2_price_val and b2_price_val != '—':
                wholesale_toman = int(float(b2_price_val) * 1000)
                b1_row[16] = str(wholesale_toman) # قیمت عمده (تومان)
            merged_count += 1
        else:
            new_b2_count += 1

    print(f"Merged {merged_count} duplicates into existing Batch 1 products.")
    print(f"Identified {new_b2_count} new products from Batch 2.")

    consolidated_products = []

    # 1. Process all B1 products
    for pid in sorted(b1_dict.keys(), key=lambda x: int(x)):
        row = b1_dict[pid]

        title = row[1].strip()
        brand = standardize_brand(row[5], title)
        category = standardize_category(pid, title)
        tags = clean_tags(row[6], brand, category, title)

        # Image preserving & enrichment
        image_url = row[8].strip()
        if not image_url:
            image_url = IMAGE_ENRICHMENT_MAP.get(str(pid), '')

        # Standardize numeric prices
        final_price = row[11].strip().replace(',', '')
        fixed_irr = row[12].strip().replace(',', '')
        wholesale_irr = row[16].strip().replace(',', '')

        p_obj = {
            'id': int(pid),
            'title': title,
            'product_type': row[2].strip() or 'ساده (واحد)',
            'parent_id': row[3].strip() or '—',
            'category': category,
            'brand': brand,
            'tags': tags,
            'image_thumb': '',
            'image_url': image_url,
            'description': row[9].strip(),
            'created_at': row[10].strip(),
            'final_price_irr': int(final_price) if final_price.isdigit() else 0,
            'fixed_price_irr': int(fixed_irr) if fixed_irr.isdigit() else (int(final_price) if final_price.isdigit() else 0),
            'base_price_usd': row[13].strip(),
            'custom_margin_percent': row[14].strip() or 'سراسری',
            'custom_fixed_fee': row[15].strip() or 'سراسری',
            'wholesale_price_irr': int(wholesale_irr) if wholesale_irr.isdigit() else 0,
            'wholesale_price_usd': row[17].strip() or '—',
            'min_wholesale_quantity': int(row[18].strip()) if row[18].strip().isdigit() else 1,
            'stock_quantity': int(row[19].strip()) if row[19].strip().isdigit() else 10,
            'low_stock_threshold': int(row[20].strip()) if row[20].strip().isdigit() else 3,
            'is_active': row[21].strip() or 'فعال',
            'channel_status': row[22].strip() or 'ارسال نشده',
            'wc_product_id': row[23].strip() or '—',
        }
        consolidated_products.append(p_obj)

    # 2. Add brand-new B2 products
    new_b2_ids = [k for k, v in B2_TO_B1.items() if v is None]
    for pid in sorted(new_b2_ids, key=lambda x: int(x)):
        meta = NEW_B2_METADATA[pid]
        b2_row = b2_dict[pid]
        img_url = IMAGE_ENRICHMENT_MAP.get(str(pid), '')

        p_obj = {
            'id': int(pid),
            'title': meta['title'],
            'product_type': 'ساده (واحد)',
            'parent_id': '—',
            'category': meta['category'],
            'brand': meta['brand'],
            'tags': meta['tags'],
            'image_thumb': '',
            'image_url': img_url,
            'description': meta['desc'],
            'created_at': b2_row[10].strip() or '2026/09/27 19:35',
            'final_price_irr': meta['fixed_price_irr'],
            'fixed_price_irr': meta['fixed_price_irr'],
            'base_price_usd': '—',
            'custom_margin_percent': 'سراسری',
            'custom_fixed_fee': 'سراسری',
            'wholesale_price_irr': meta['wholesale_price_irr'],
            'wholesale_price_usd': '—',
            'min_wholesale_quantity': 1,
            'stock_quantity': 10,
            'low_stock_threshold': 3,
            'is_active': 'فعال',
            'channel_status': 'ارسال نشده',
            'wc_product_id': '—',
        }
        consolidated_products.append(p_obj)

    print(f"Total consolidated unique products: {len(consolidated_products)}")

    # Apply calibrated retail prices from Iranian market research and 20% wholesale discount
    # Also calculate USD base price and USD wholesale price by dividing Toman by 245,000 (dollar rate 245)
    for p in consolidated_products:
        pid = p['id']
        if pid in RETAIL_PRICE_MAP:
            ret_price = RETAIL_PRICE_MAP[pid]
            p['final_price_irr'] = ret_price
            p['fixed_price_irr'] = ret_price
            p['wholesale_price_irr'] = int(round(ret_price * 0.80, -3))
            p['base_price_usd'] = round(ret_price / 245000, 2)
            p['wholesale_price_usd'] = round(p['wholesale_price_irr'] / 245000, 2)

    # Sort catalog professionally: Parent category > Subcategory > Brand > ID
    consolidated_products.sort(key=lambda p: (p['category'], p['brand'], p['id']))

    return consolidated_products

def export_to_csv(products, filepath):
    headers = [
        'کد محصول (ID)',
        'عنوان کالا',
        'نوع محصول',
        'شناسه والد',
        'دسته',
        'برند',
        'برچسب',
        'تصویر شاخص',
        'آدرس تصویر',
        'توضیحات',
        'تاریخ ثبت',
        'قیمت نهایی تک',
        'قیمت ثابت (تومان)',
        'قیمت پایه ($)',
        'سود اختصاصی (٪)',
        'کارمزد ثابت (تومان)',
        'قیمت عمده (تومان)',
        'قیمت عمده ($)',
        'حداقل تعداد عمده',
        'موجودی انبار',
        'آستانه هشدار کسری',
        'وضعیت فروشگاه',
        'وضعیت در کانال',
        'شناسه ووکامرس',
    ]

    with open(filepath, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(headers)
        for p in products:
            writer.writerow([
                p['id'],
                p['title'],
                p['product_type'],
                p['parent_id'],
                p['category'],
                p['brand'],
                p['tags'],
                p['image_thumb'],
                p['image_url'],
                p['description'],
                p['created_at'],
                p['final_price_irr'],
                p['fixed_price_irr'],
                f"{p['base_price_usd']:.2f}" if isinstance(p['base_price_usd'], (int, float)) else p['base_price_usd'],
                p['custom_margin_percent'],
                p['custom_fixed_fee'],
                p['wholesale_price_irr'],
                f"{p['wholesale_price_usd']:.2f}" if isinstance(p['wholesale_price_usd'], (int, float)) else p['wholesale_price_usd'],
                p['min_wholesale_quantity'],
                p['stock_quantity'],
                p['low_stock_threshold'],
                p['is_active'],
                p['channel_status'],
                p['wc_product_id'],
            ])
    print(f"Exported CSV to {filepath} ({len(products)} rows)")

def export_to_xlsx(products, filepath):
    headers = [
        ('کد محصول (ID)', 14, 'center'),
        ('تصویر شاخص', 12, 'center'),
        ('عنوان کالا', 48, 'right'),
        ('نوع محصول', 14, 'center'),
        ('شناسه والد', 12, 'center'),
        ('دسته‌بندی (والد > زیردسته)', 35, 'right'),
        ('برند', 24, 'right'),
        ('برچسب‌ها', 32, 'right'),
        ('آدرس تصویر', 45, 'left'),
        ('قیمت نهایی تک‌فروشی (تومان)', 24, 'center'),
        ('قیمت ثابت (تومان)', 20, 'center'),
        ('قیمت پایه ($)', 14, 'center'),
        ('سود اختصاصی (٪)', 16, 'center'),
        ('کارمزد ثابت (تومان)', 18, 'center'),
        ('قیمت عمده (تومان)', 20, 'center'),
        ('قیمت عمده ($)', 14, 'center'),
        ('حداقل تعداد عمده', 16, 'center'),
        ('موجودی انبار', 14, 'center'),
        ('آستانه هشدار کسری', 16, 'center'),
        ('وضعیت فروشگاه', 16, 'center'),
        ('وضعیت در کانال', 16, 'center'),
        ('شناسه ووکامرس', 16, 'center'),
        ('توضیحات کامل', 55, 'right'),
        ('تاریخ ثبت', 20, 'center'),
    ]

    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
  <Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>"""

    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""

    wb_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

    wb = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
    <sheet name="کاتالوگ استاندارد کالاها" sheetId="1" r:id="rId1"/>
  </sheets>
</workbook>"""

    styles = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <fonts count="4">
    <font><sz val="10"/><name val="Tahoma"/></font>
    <font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Tahoma"/></font>
    <font><sz val="9.5"/><name val="Tahoma"/></font>
    <font><b/><sz val="9.5"/><color rgb="FF0F172A"/><name val="Tahoma"/></font>
  </fonts>
  <fills count="4">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF0F172A"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFE2E8F0"/></left>
      <right style="thin"><color rgb="FFE2E8F0"/></right>
      <top style="thin"><color rgb="FFE2E8F0"/></top>
      <bottom style="thin"><color rgb="FFE2E8F0"/></bottom>
    </border>
  </borders>
  <cellStyleXfs count="1">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>
  </cellStyleXfs>
  <cellXfs count="6">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">
      <alignment horizontal="center" vertical="center" wrapText="1"/>
    </xf>
    <xf numFmtId="0" fontId="2" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1">
      <alignment horizontal="right" vertical="center" wrapText="1"/>
    </xf>
    <xf numFmtId="0" fontId="2" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1">
      <alignment horizontal="center" vertical="center" wrapText="1"/>
    </xf>
    <xf numFmtId="0" fontId="2" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1">
      <alignment horizontal="left" vertical="center" wrapText="1"/>
    </xf>
    <xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">
      <alignment horizontal="center" vertical="center" wrapText="1"/>
    </xf>
  </cellXfs>
</styleSheet>"""

    cols_xml = "<cols>\n"
    for i, (_, width, _) in enumerate(headers, start=1):
        cols_xml += f'  <col min="{i}" max="{i}" width="{width}" customWidth="1"/>\n'
    cols_xml += "</cols>"

    def get_col_letter(col_idx):
        result = ""
        while col_idx > 0:
            col_idx, remainder = divmod(col_idx - 1, 26)
            result = chr(65 + remainder) + result
        return result

    rows_xml = []
    h_cells = []
    for c_idx, (h_title, _, _) in enumerate(headers, start=1):
        cell_ref = f"{get_col_letter(c_idx)}1"
        safe_t = saxutils.escape(h_title)
        h_cells.append(f'<c r="{cell_ref}" s="1" t="inlineStr"><is><t>{safe_t}</t></is></c>')
    rows_xml.append(f'<row r="1" ht="28" customHeight="1">{"".join(h_cells)}</row>')

    for r_idx, p in enumerate(products, start=2):
        row_cells = []
        row_data = [
            (str(p['id']), 3),
            ('', 3),
            (p['title'], 2),
            (p['product_type'], 3),
            (str(p['parent_id']), 3),
            (p['category'], 2),
            (p['brand'], 2),
            (p['tags'], 2),
            (p['image_url'], 4),
            (f"{p['final_price_irr']:,} تومان" if p['final_price_irr'] else "—", 3),
            (f"{p['fixed_price_irr']:,} تومان" if p['fixed_price_irr'] else "—", 3),
            (f"${p['base_price_usd']:.2f}" if isinstance(p['base_price_usd'], (int, float)) else str(p['base_price_usd']), 3),
            (str(p['custom_margin_percent']), 3),
            (str(p['custom_fixed_fee']), 3),
            (f"{p['wholesale_price_irr']:,} تومان" if p['wholesale_price_irr'] else "—", 3),
            (f"${p['wholesale_price_usd']:.2f}" if isinstance(p['wholesale_price_usd'], (int, float)) else str(p['wholesale_price_usd']), 3),
            (str(p['min_wholesale_quantity']), 3),
            (str(p['stock_quantity']), 3),
            (str(p['low_stock_threshold']), 3),
            (str(p['is_active']), 3),
            (str(p['channel_status']), 3),
            (str(p['wc_product_id']), 3),
            (p['description'], 2),
            (p['created_at'], 3),
        ]

        for c_idx, (val, style_id) in enumerate(row_data, start=1):
            cell_ref = f"{get_col_letter(c_idx)}{r_idx}"
            safe_val = saxutils.escape(str(val))
            row_cells.append(f'<c r="{cell_ref}" s="{style_id}" t="inlineStr"><is><t>{safe_val}</t></is></c>')

        rows_xml.append(f'<row r="{r_idx}" ht="24" customHeight="1">{"".join(row_cells)}</row>')

    sheet1 = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetViews>
    <sheetView tabSelected="1" workbookViewId="0" rightToLeft="1"/>
  </sheetViews>
  <sheetFormatPr defaultRowHeight="20"/>
  {cols_xml}
  <sheetData>
    {"".join(rows_xml)}
  </sheetData>
</worksheet>"""

    with zipfile.ZipFile(filepath, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/workbook.xml", wb)
        zf.writestr("xl/styles.xml", styles)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)

    print(f"Exported styled XLSX to {filepath} ({len(products)} rows)")

def export_taxonomy_json(products, filepath):
    taxonomy = {}
    brand_counts = {}

    for p in products:
        cat = p['category']
        if '>' in cat:
            parent, child = [x.strip() for x in cat.split('>', 1)]
        else:
            parent, child = cat, 'عمومی'

        if parent not in taxonomy:
            taxonomy[parent] = {'count': 0, 'subcategories': {}}
        taxonomy[parent]['count'] += 1

        if child not in taxonomy[parent]['subcategories']:
            taxonomy[parent]['subcategories'][child] = 0
        taxonomy[parent]['subcategories'][child] += 1

        b = p['brand']
        brand_counts[b] = brand_counts.get(b, 0) + 1

    summary = {
        'total_unique_products': len(products),
        'total_images_populated': sum(1 for p in products if p['image_url']),
        'total_parent_categories': len(taxonomy),
        'taxonomy': taxonomy,
        'brands_breakdown': dict(sorted(brand_counts.items(), key=lambda x: x[1], reverse=True))
    }

    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print(f"Exported taxonomy JSON to {filepath}")

if __name__ == '__main__':
    prods = process_catalog()
    os.makedirs('data', exist_ok=True)
    export_to_csv(prods, 'data/cleaned_products_catalog.csv')
    export_to_xlsx(prods, 'data/cleaned_products_catalog.xlsx')
    export_taxonomy_json(prods, 'data/category_hierarchy.json')
    print("Catalog processing complete!")
