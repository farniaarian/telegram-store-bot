# 🐧 راهنمای جامع و بدون نقص استقرار پروژه روی سرور اوبونتو (Ubuntu 22.04 / 24.04 LTS)
# Complete Foolproof Production Deployment Guide

این راهنما یک دستورالعمل گام‌به‌گام، قطعی و جامع برای استقرار کامل **پلتفرم یکپارچه فروشگاه تلگرام، مینی‌اپ (TMA)، سایت فروشگاهی سئو و پنل مدیریت تحت وب** روی یک سرور مجازی یا اختصاصی لینوکس خام اوبونتو است. تمامی مراحل به گونه‌ای تدوین شده‌اند که فرآیند استقرار بدون هیچ‌گونه سوال، ابهام یا خطای پیش‌بینی‌نشده به پایان برسد.

---

## 📑 فهرست گام‌های استقرار
1. [پیش‌نیازهای سرور و تنظیمات دامنه (DNS)](#۱-پیشنیازهای-سرور-و-تنظیمات-دامنه)
2. [آماده‌سازی اولیه، پکیج‌ها و فایروال اوبونتو](#۲-آمادهسازی-اولیه-پکیجها-و-فایروال-امن)
3. [نصب رسمی داکر و داکر کامپوز (Docker & Docker Compose)](#۳-نصب-رسمی-داکر-و-داکر-کامپوز)
4. [کلون کردن مخزن پروژه و ساخت دایرکتوری‌های پایدار](#۴-دریافت-پروژه-و-تنظیم-دسترسی-دایرکتوریها)
5. [پیکربندی متغیرهای محیطی با فایل تمپلیت (.env)](#۵-پیکربندی-متغیرهای-محیطی-با-فایل-تمپلیت)
6. [راه‌اندازی معکوس با Nginx و گواهی رایگان SSL (تک‌دامنه و دو‌دامنه)](#۶-راهاندازی-وبسرور-nginx-و-گواهی-ssl-رایگان)
7. [اجرا و بیلد نهایی پروژه با Docker Compose](#۷-اجرا-و-بیلد-نهایی-پروژه-با-docker-compose)
8. [تنظیمات کامل ربات و مینی‌اپ در بات‌فادر (@BotFather)](#۸-تنظیمات-ربات-و-مینیاپ-در-باتفادر)
9. [پیکربندی سوپرگروه عملیاتی و ساخت خودکار ۶ تاپیک](#۹-پیکربندی-سوپرگروه-عملیاتی-و-ساخت-خودکار-۶-تاپیک)
10. [ورود اولیه به پنل مدیریت و شخصی‌سازی سایت](#۱۰-ورود-اولیه-به-پنل-مدیریت-و-شخصیسازی-سایت)
11. [دستورات کاربردی مانیتورینگ، آپدیت و پشتیبان‌گیری](#۱۱-دستورات-کاربردی-مانیتورینگ-آپدیت-و-پشتیبانگیری)
12. [عیب‌یابی جامع و حل خطاهای احتمالی (Troubleshooting)](#۱۲-عیب‌یابی-جامع-و-حل-خطاهای-احتمالی)

---

## ۱. پیش‌نیازهای سرور و تنظیمات دامنه

### مشخصات سخت‌افزاری پیشنهادی:
- **سیستم‌عامل:** Ubuntu 22.04 LTS یا Ubuntu 24.04 LTS (نسخه ۶۴ بیتی ترجیحاً خام و تازه نصب‌شده)
- **رم (RAM):** حداقل ۱ گیگابایت (پیشنهادی ۲ گیگابایت برای پروژه‌های پربازدید)
- **پردازنده (CPU):** حداقل ۱ هسته (پیشنهادی ۲ هسته)
- **دیسک (Storage):** حداقل ۱۵ گیگابایت حافظه پرسرعت SSD یا NVMe

### تنظیم رکورد دامنه (DNS Configuration):
طبق استاندارد تلگرام، وب‌اپلیکیشن‌ها (Mini Apps) **الزاماً باید از پروتکل HTTPS با گواهی معتبر SSL** استفاده کنند.
شما می‌توانید یکی از دو ساختار زیر را برای دامنه خود انتخاب فرمایید:
- **سناریوی الف (تک‌دامنه - ساده):**
  - یک دامنه یا زیردامنه مانند `shop.yourdomain.com`
  - در این حالت: سایت فروشگاهی روی `/`، مینی‌اپ روی `/webapp` و پنل مدیریت روی `/admin` در دسترس هستند.
- **سناریوی ب (دو ساب‌دامنه مجزا - پیشنهادی و بسیار حرفه‌ای):**
  - ساب‌دامنه ۱ (ویترین سایت فروشگاهی): `shop.yourdomain.com`
  - ساب‌دامنه ۲ (پنل مدیریت و ربات): `bot.yourdomain.com`

**نحوه تنظیم در پنل DNS (مثلاً کلودفلر Cloudflare یا ارائه‌دهنده دامنه):**
یک یا دو رکورد از نوع `A Record` بسازید:
- نام (Name): `shop` ⬅️ مقدار (Content): `آی‌پی سرور اوبونتو` (پروکسی کلودفلر در زمان دریافت SSL ترجیحاً خاموش/DNS Only باشد یا SSL روی Full باشد).
- نام (Name): `bot` ⬅️ مقدار (Content): `آی‌پی سرور اوبونتو`.

---

## ۲. آماده‌سازی اولیه، پکیج‌ها و فایروال امن

با استفاده از ترمینال و SSH به سرور متصل شوید:
```bash
ssh root@YOUR_SERVER_IP
```

### مرحله ۲.۱: بروزرسانی مخازن لینوکس
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y curl wget git nano ufw ca-certificates gnupg lsb-release
```

### مرحله ۲.۲: تنظیم بهینه‌سازی حافظه برای ردیس
جهت جلوگیری از خطای کمبود حافظه کانتینر Redis در سیستم‌عامل، مقدار overcommit memory را فعال کنید:
```bash
sudo sysctl vm.overcommit_memory=1
echo "vm.overcommit_memory = 1" | sudo tee -a /etc/sysctl.conf
```

### مرحله ۲.۳: تنظیم فایروال (UFW)
پورت‌های ضروری وب، SSL و دسترسی SSH را باز کرده و فایروال را فعال کنید:
```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

---

## ۳. نصب رسمی داکر و داکر کامپوز

پروژه به صورت کانتینری و داکرایز شده توسعه داده شده است. با دستورات زیر آخرین نسخه پایدار موتور داکر و پلاگین Docker Compose را از مخزن رسمی Docker نصب کنید:

```bash
# ۱. ایجاد مسیر کلیدهای امنیتی
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

# ۲. اضافه کردن مخزن رسمی داکر به پکیج منیجر اوبونتو
echo \
  "deb [arch="$(dpkg --print-architecture)" signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  "$(. /etc/os-release && echo "$VERSION_CODENAME")" stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# ۳. آپدیت پکیج‌ها و نصب Docker Engine و پلاگین Compose
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# ۴. فعال‌سازی و راه‌اندازی سرویس داکر در بوت سیستم
sudo systemctl enable docker
sudo systemctl start docker

# ۵. تست صحت نصب
docker --version
docker compose version
```
*(خروجی باید نسخه‌های داکر ۲۴ یا بالاتر و داکر کامپوز v2.x را نمایش دهد).*

---

## ۴. دریافت پروژه و تنظیم دسترسی دایرکتوری‌ها

پروژه را داخل مسیر استاندارد `/opt` دریافت (کلون) کنید:

```bash
cd /opt
sudo git clone https://github.com/ArianFR/telegram-store-bot.git storebot
cd /opt/storebot
```

### ایجاد پوشه‌های محلی داده‌ها و فایل‌های آپلودی:
پوشه‌های لازم برای نگهداری پایدار دیتابیس SQLite، تصاویر کالاها، فیش‌های بانکی و بکاپ‌ها را بسازید:
```bash
mkdir -p data/backups uploads/products uploads/receipts uploads/broadcasts
sudo chmod -R 775 data uploads
```

---

## ۵. پیکربندی متغیرهای محیطی با فایل تمپلیت

فایل تمپلیت آماده را به فایل اصلی `.env` کپی کنید:
```bash
cp .env.template .env
nano .env
```

فایل `.env` دارای توضیحات کامل فارسی است. مقادیر زیر را به دقت پر کنید:

```ini
# ۱. ربات تلگرام:
BOT_TOKEN=1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567
ADMIN_IDS=123456789

# ۲. سوپرگروه گزارشات (آیدی عددی که با 100- شروع می‌شود):
SUPERGROUP_ID=-1001234567890
TOPIC_ORDERS_ID=0
TOPIC_RECEIPTS_ID=0
TOPIC_INVENTORY_ID=0
TOPIC_ACTIVE_ORDERS_ID=0
TOPIC_BACKUPS_ID=0
TOPIC_USERS_ID=0

# ۳. رفرال و کیف پول:
DEFAULT_REFERRAL_REWARD_PERCENT=5.0
DEFAULT_REFERRAL_ORDER_LIMIT=1

# ۴. دیتابیس و ردیس:
DATABASE_URL=sqlite+aiosqlite:///./data/store.db
REDIS_URL=redis://redis:6379/0

# ۵. وب‌سرور و مدیریت:
COMPOSE_PROJECT_NAME=store
WEB_HOST=0.0.0.0
WEB_PORT=8000
WEBAPP_URL=https://shop.yourdomain.com
WEB_ADMIN_USERNAME=admin
WEB_ADMIN_PASSWORD=MyStrongPassword2026!
SECRET_KEY=9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0f9a8b

# ۶. فروشگاه وب مستقل، برندینگ و سئو:
STORE_NAME=پت شاپ آنلاین مانلی
STORE_SLOGAN=خرید آنلاین با بهترین کیفیت و تضمین اصالت
STORE_DESCRIPTION=مرکز تخصصی خوراک و ملزومات حیوانات خانگی با ارسال سریع و اصالت کالا
STORE_KEYWORDS=پت شاپ آنلاین, خرید غذای سگ و گربه, فروشگاه حیوانات خانگی
STORE_PHONE=021-12345678
STORE_ADDRESS=تهران، خیابان ولیعصر
STORE_HOURS=شنبه تا چهارشنبه ۹ الی ۱۸ | پنج‌شنبه ۹ الی ۱۴
STORE_THEME_COLOR=#f59e0b
STORE_CURRENCY=IRT
STORE_CURRENCY_SYMBOL=تومان
TELEGRAM_CHANNEL=@your_channel
TELEGRAM_SUPPORT=@your_support
STOREFRONT_DOMAIN=shop.yourdomain.com
STOREFRONT_URL=https://shop.yourdomain.com
ADMIN_DOMAIN=bot.yourdomain.com

# ۷. فرمول قیمت‌گذاری ارز:
DEFAULT_USD_RATE=95000.0
DEFAULT_MARGIN_PERCENT=15.0
DEFAULT_FIXED_FEE=20000.0
DAILY_UPDATE_HOUR=9
DAILY_UPDATE_MINUTE=30

# ۸. ووکامرس (در صورت عدم نیاز روی false بماند):
WOOCOMMERCE_ENABLED=false
```

> 💾 **نحوه ذخیره در ویرایشگر nano:** کلیدهای ترکیبی `Ctrl + O` و سپس `Enter` را فشار دهید، سپس با `Ctrl + X` خارج شوید.

---

## ۶. راه‌اندازی وب‌سرور Nginx و گواهی SSL رایگان

از وب‌سرور Nginx به عنوان Reverse Proxy پرسرعت و مدیریت‌کننده SSL رایگان Let's Encrypt استفاده می‌کنیم.

### مرحله ۶.۱: نصب Nginx و ماژول Certbot
```bash
sudo apt install -y nginx certbot python3-certbot-nginx
```

### مرحله ۶.۲: ایجاد کانفیگ Nginx
یک فایل تنظیمات اختصاصی برای سایت بسازید:
```bash
sudo nano /etc/nginx/sites-available/storebot.conf
```

محتوای زیر را بسته به ساختار دامنه خود در فایل قرار دهید:

#### اگر از یک دامنه استفاده می‌کنید (مثلاً `shop.yourdomain.com`):
```nginx
server {
    listen 80;
    server_name shop.yourdomain.com;

    client_max_body_size 64M;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

#### اگر از دو ساب‌دامنه تفکیک‌شده استفاده می‌کنید (`shop.yourdomain.com` و `bot.yourdomain.com`):
```nginx
server {
    listen 80;
    server_name shop.yourdomain.com bot.yourdomain.com;

    client_max_body_size 64M;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### مرحله ۶.۳: فعال‌سازی کانفیگ در Nginx
```bash
sudo ln -s /etc/nginx/sites-available/storebot.conf /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```
*(دستور `nginx -t` باید عبارت `syntax is ok` و `test is successful` را نمایش دهد).*

### مرحله ۶.۴: دریافت گواهینامه امنیتی رایگان SSL
با اجرای Certbot، گواهی SSL برای دامنه‌ها صادر شده و Nginx به طور خودکار به HTTPS ارتقا می‌یابد:

**برای تک‌دامنه:**
```bash
sudo certbot --nginx -d shop.yourdomain.com --non-interactive --agree-tos -m your_email@gmail.com
```

**برای دو ساب‌دامنه:**
```bash
sudo certbot --nginx -d shop.yourdomain.com -d bot.yourdomain.com --non-interactive --agree-tos -m your_email@gmail.com
```

*(تجدید گواهینامه به صورت خودکار توسط کران‌جاب Certbot سیستم هر ۶۰ روز انجام می‌پذیرد).*

---

## ۷. اجرا و بیلد نهایی پروژه با Docker Compose

اکنون وارد مسیر پروژه شده و کل پروژه (وب‌سایت، وب‌پنل، ربات و ردیس) را اجرا کنید:

```bash
cd /opt/storebot
docker compose up -d --build
```

### بررسی سلامت و اجرای کانتینرها:
```bash
docker compose ps
```
خروجی باید وضعیت کانتینرها را `Up (healthy)` نمایش دهد:
```text
NAME                     IMAGE                  COMMAND               SERVICE         STATUS
storebot_app             storebot-app           "python main.py"      app             Up (healthy)
storebot_redis           redis:7-alpine         "docker-entrypoint…"  redis           Up (healthy)
```

### مشاهده لاگ‌های آغازین سیستم:
```bash
docker compose logs -f --tail=50
```
در لاگ‌ها پیام‌های زیر نشان‌دهنده اجرای موفقیت‌آمیز تمام ماژول‌هاست:
- `[INFO] Database initialized successfully.`
- `[INFO] Scheduler started with daily jobs: Daily USD at 09:30, Daily Report at 23:55, Nightly Backup at 23:58`
- `[INFO] Application startup complete.`
- `[INFO] Bot polling started successfully.`

---

## ۸. تنظیمات ربات و مینی‌اپ در بات‌فادر (@BotFather)

برای این که مشتریان بتوانند دکمه مینی‌اپ و منوهای فروشگاه را به زیبایی داخل تلگرام ببینند:

### ۱. تنظیم دکمه مینی‌اپ (Menu Button):
1. در تلگرام وارد ربات **[@BotFather](https://t.me/botfather)** شوید.
2. دستور `/mybots` را فرستاده و ربات خود را انتخاب کنید.
3. مسیر: **Bot Settings ⬅️ Menu Button ⬅️ Configure menu button**.
4. آدرس مینی‌اپ خود را ارسال کنید:
   ```text
   https://shop.yourdomain.com/webapp
   ```
5. عنوان دکمه را تایپ کنید: `🛍 ورود به فروشگاه` یا `🛍 Open Store`.

### ۲. تنظیم فهرست دستورات (Bot Commands):
در BotFather گزینه **Edit Bot ⬅️ Edit Commands** را انتخاب کرده و لیست زیر را ارسال فرمایید:
```text
start - 🚀 شروع و نمایش کاتالوگ فروشگاه
search - 🔍 جستجوی هوشمند کالاها
myorders - 📦 پیگیری و مشاهده سفارش‌های من
cart - 🛒 مشاهده سبد خرید و تسویه حساب
currency - 💱 انتخاب واحد پول (تومان / دلار / یورو)
help - ℹ️ راهنمای خرید و ارتباط با پشتیبانی
```

### ۳. ساخت شورت‌کات وب‌اپ (Web App Direct Link):
دستور `/newapp` را در BotFather ارسال کرده و یک نام مانند `shop` انتخاب کنید تا خریداران با لینک مستقیم `t.me/YourBot/shop` بتوانند فروشگاه را تمام‌صفحه باز کنند.

---

## ۹. پیکربندی سوپرگروه عملیاتی و ساخت خودکار ۶ تاپیک

پلتفرم به یک سوپرگروه با قابلیت تاپیک (Topics) متصل می‌شود تا امور سفارش‌ها، فیش‌ها، انبارداری و بکاپ‌ها توسط پرسنل و ادمین‌ها مدیریت شود.

۱. در تلگرام یک گروه معمولی بسازید.
۲. وارد تنظیمات گروه شوید و گزینه **Topics** (مباحث) را فعال کنید (این کار گروه را به Supergroup تبدیل می‌کند).
۳. ربات فروشگاه را به گروه اضافه کنید.
۴. ربات را **مدیر گروه (Administrator)** کنید و تیک‌های دسترسی زیر را به آن بدهید:
   - ✅ **Manage Topics** (ساخت و مدیریت مباحث)
   - ✅ **Delete Messages** (پاک کردن پیام‌ها)
   - ✅ **Pin Messages** (پین کردن پیام‌ها)
   - ✅ **Post Messages** (ارسال پیام)
۵. آیدی عددی سوپرگروه را پیدا کنید (یک پیام در گروه بفرستید و آن را به ربات @userinfobot یا @rawdatabot فوروارد کنید؛ آیدی سوپرگروه با `100-` شروع می‌شود).
۶. آیدی را در فایل `.env` در متغیر `SUPERGROUP_ID` قرار داده و ذخیره کنید (یا از طریق پنل وب در صفحه `/admin/settings` وارد نمایید).
۷. اکنون داخل سوپرگروه، دستور زیر را ارسال کنید:
   ```text
   /setup_topics
   ```
۸. ربات فوراً **۶ تاپیک استاندارد** زیر را با آیکون‌های رسمی ایجاد می‌کند:
   - 🛒 **سفارشات و گزارش‌های فروش (`TOPIC_ORDERS_ID`)**: صدور آنی فاکتور خریدها و گزارش مالی شبانه.
   - 💳 **فیش‌های واریزی و حسابداری (`TOPIC_RECEIPTS_ID`)**: ارسال عکس فیش خریداران با دکمه‌های «✅ تایید فیش» و «❌ رد فیش».
   - 🚚 **سفارش‌های فعال و ارسال (`TOPIC_ACTIVE_ORDERS_ID`)**: مدیریت آماده‌سازی و دکمه «[📦 اعلام ارسال شد]» برای انبار.
   - ⚠️ **هشدار موجودی و انبار (`TOPIC_INVENTORY_ID`)**: اعلام کالاهایی که موجودی آن‌ها تمام شده یا به آستانه بحرانی رسیده است.
   - 💾 **بکاپ‌های پایگاه داده (`TOPIC_BACKUPS_ID`)**: ارسال فایل زیپ رمزنگاری‌شده بکاپ هر شب ساعت ۲۳:۵۸.
   - 👥 **کاربران، احراز هویت و باشگاه مشتریان (`TOPIC_USERS_ID`)**: گزارش عضویت کاربران جدید، ثبت معرف و شارژ کیف پول.

---

## ۱۰. ورود اولیه به پنل مدیریت و شخصی‌سازی سایت

مرورگر خود را باز کرده و به آدرس مدیریت بروید:
```text
https://bot.yourdomain.com/admin/login
یا
https://shop.yourdomain.com/admin/login
```
با نام کاربری و رمزی که در فایل `.env` مشخص کرده‌اید وارد شوید.

### گام‌های پیشنهادی پس از ورود:
1. **مدیریت کارت‌های پرداخت نوبتی (`/admin/cards`):** شماره کارت‌های بانکی شتاب یا حساب‌های ارزی (پی‌پال، ویزا، مسترکارت) را ثبت و فعال کنید.
2. **شخصی‌سازی ظاهر سایت فروشگاه (`/admin/storefront`):** در بخش **مدیریت سایت فروشگاهی**، بنر هیرو، عنوان و توضیحات اصلی، آیکون‌ها، متن نوار اعلان بالای سایت، اطلاعات تماس و نمادهای اعتماد را تنظیم و ذخیره کنید تا بلادرنگ در ظاهر سایت اعمال شوند.
3. **تعریف روش‌های ارسال (`/admin/shipping`):** روش‌های پست پیشتاز، پیک موتوری، تیپاکس و تحویل حضوری را همراه با کرایه‌های مربوطه مشخص نمایید.
4. **افزودن محصولات:** محصولات را به صورت تکی یا دسته‌ای با فایل اکسل استاندارد (`/admin/products/import`) وارد کنید.

---

## ۱۱. دستورات کاربردی مانیتورینگ، آپدیت و پشتیبان‌گیری

### بروزرسانی سریع کدها با آخرین نسخه گیت‌هاب:
```bash
cd /opt/storebot
git pull origin main
docker compose up -d --build
```

### مشاهده لاگ‌های زنده سیستم:
```bash
docker compose logs -f --tail=100 app
```

### وضعیت کانتینرها:
```bash
docker compose ps
```

### ری‌استارت کل سرویس‌ها:
```bash
docker compose restart
```

### خاموش و روشن کردن کامل:
```bash
docker compose down
docker compose up -d
```

### تهیه بکاپ دستی فوری از دیتابیس:
فایل‌های دیتابیس در مسیر `/opt/storebot/data/store.db` ذخیره می‌شوند. برای کپی سریع دستی:
```bash
cp /opt/storebot/data/store.db /opt/storebot/data/backups/manual_backup_$(date +%Y%m%d_%H%M%S).db
```

---

## ۱۲. عیب‌یابی جامع و حل خطاهای احتمالی (Troubleshooting)

### خطای ۱: صفحه Nginx خطای `502 Bad Gateway` می‌دهد
- **علت:** کانتینر پایتون هنوز بالا نیامده یا به دلیل خطای تنظیمات کرش کرده است.
- **راه‌حل:** لاگ‌های کانتینر اپ را بررسی کنید:
  ```bash
  docker compose logs -f app
  ```
  مطمئن شوید مقدار `WEB_PORT=8000` در `.env` دستکاری نشده باشد و پورت ۸۰۰۰ توسط برنامه دیگری در سیستم اشغال نشده باشد.

### خطای ۲: ارور `Conflict: terminated by other getUpdates request` در لاگ تلگرام
- **علت:** یک نسخه از ربات به طور همزمان روی سیستم یا کامپیوتر دیگری با همان `BOT_TOKEN` در حال اجراست.
- **راه‌حل:** هرگونه اسکریپت در حال اجرای محلی در کامپیوتر یا کانتینرهای قدیمی را متوقف کنید.

### خطای ۳: تصاویر آپلود شده فیش یا محصولات نمایش داده نمی‌شوند یا خطای ۴۱۳ (Payload Too Large)
- **علت:** محدودیت حجم آپلود در تنظیمات Nginx.
- **راه‌حل:** خط `client_max_body_size 64M;` را در فایل `/etc/nginx/sites-available/storebot.conf` داخل بلاک `server` اضافه کرده و `sudo systemctl reload nginx` را بزنید. همچنین دسترسی پوشه uploads را با `chmod -R 775 /opt/storebot/uploads` تنظیم فرمایید.

### خطای ۴: مینی‌اپ در گوشی باز نمی‌شود یا ارور SSL می‌دهد
- **علت:** دامنه دارای گواهینامه معتبر HTTPS نیست یا در کلودفلر حالت SSL روی Flexible قرار دارد.
- **راه‌حل:** در داشبورد کلودفلر وارد تب **SSL/TLS** شوید و وضعیت را روی **Full (strict)** بگذارید. در سرور نیز دستور `sudo certbot renew` را بزنید تا گواهی معتبر تایید شود.

### خطای ۵: ارتباط با ووکامرس خطای ۴۰۰ یا ۴۰۱ می‌دهد
- **علت:** پیوندهای یکتا در وردپرس روی حالت پیش‌فرض است یا سکرت وبهوک مطابقت ندارد.
- **راه‌حل:** در پیشخوان وردپرس به **تنظیمات ⬅️ پیوندهای یکتا** رفته و آن را روی **نام نوشته (Post name)** ذخیره کنید. در وب‌پنل ربات به بخش اتصال ووکامرس رفته و روی **تست زنده ارتباط** کلیک نمایید.

---

🎯 **سیستم شما اکنون با بالاترین استانداردهای امنیتی، پایداری بالا و مقیاس‌پذیری کامل به صورت ۲۴/۷ روی سرور فعال است.**
