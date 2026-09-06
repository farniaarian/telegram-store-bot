# 🐧 راهنمای جامع نصب و استقرار روی سرور اوبونتوی خام (Ubuntu 22.04 / 24.04 LTS)
# Complete Fresh Ubuntu Server Deployment Guide

این راهنما گام‌به‌گام و از صفر مطلق (از زمان خرید سرور مجازی لینوکس خام تا اجرای نهایی ربات، مینی‌اپ تلگرام با دامنه اختصاصی و SSL رایگان) را آموزش می‌دهد.

---

## 📋 فهرست مطالب
1. [پیش‌نیازهای سخت‌افزاری و دامنه](#1-پیش‌نیازها)
2. [آماده‌سازی اولیه سرور اوبونتو](#2-آماده‌سازی-اولیه-سرور)
3. [نصب داکر و داکر کامپوز (Docker & Docker Compose)](#3-نصب-داکر)
4. [کلون کردن پروژه از گیت‌هاب](#4-کلون-کردن-پروژه)
5. [تنظیم فایل پیکربندی محیطی (.env)](#5-تنظیم-فایل-env)
6. [راه‌اندازی دامنه و گواهی SSL رایگان با Nginx و Certbot](#6-تنظیم-دامنه-و-ssl-برای-مینی‌اپ)
7. [اجرای پروژه با داکر کامپوز](#7-اجرای-پروژه)
8. [تنظیم مینی‌اپ در بات‌فادر (@BotFather)](#8-تنظیم-مینی‌اپ-در-تلگرام)
9. [معرفی سوپرگروه به ربات جهت ساخت تاپیک‌ها](#9-تنظیم-سوپرگروه-گزارشات)
10. [دستورات کاربردی مانیتورینگ، لاگ و نگهداری](#10-دستورات-مدیریتی-و-بروزرسانی)
11. [عیب‌یابی خطاهای متداول](#11-عیب‌یابی-troubleshooting)

---

## ۱. پیش‌نیازها

- **سیستم‌عامل**: Ubuntu 22.04 LTS یا Ubuntu 24.04 LTS (خام و تازه نصب‌شده)
- **حداقل سخت‌افزار**:
  - ۱ گیگابایت رم (RAM: 1GB+)
  - ۱ هسته پردازنده (CPU: 1 Core+)
  - ۱۰ گیگابایت حافظه دیسک (SSD/NVMe: 10GB+)
- **یک دامنه یا زیردامنه فعال**:
  - مثال: `shop.yourdomain.com`
  - رکورد `A` دامنه خود را در کلودفلر (Cloudflare) یا پنل دامنه به **IP سرور اوبونتو** متصل کنید.
  - *نکته*: مینی‌اپ‌های تلگرام (Telegram Mini App) طبق الزامات رسمی تلگرام **حتماً باید دارای پروتکل HTTPS با گواهینامه معتبر SSL باشند.**

---

## ۲. آماده‌سازی اولیه سرور

ابتدا با دستور SSH به سرور متصل شوید:
```bash
ssh root@YOUR_SERVER_IP
```

### بروزرسانی بسته‌های اوبونتو:
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y curl wget git nano ufw ca-certificates gnupg lsb-release

### نصب ردیس (Redis Server - در صورت اجرای بدون داکر):
اگر قصد دارید پروژه را خارج از داکر اجرا کنید، نصب ردیس الزامی است:
```bash
sudo apt install -y redis-server
sudo systemctl enable redis-server
sudo systemctl start redis-server
```
*(توجه: در صورتی که طبق این راهنما از داکر کامپوز استفاده می‌کنید، نیازی به این مرحله نیست و کانتینر Redis به صورت خودکار اجرا می‌شود.)*
```

### تنظیم فایروال (UFW Firewall):
پورت‌های ضروری (SSH، وب و SSL) را باز کنید:
```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

---

## ۳. نصب داکر (Docker Engine & Docker Compose)

نصب آخرین نسخه رسمی داکر از مخازن رسمی Docker:

```bash
# ۱. اضافه کردن کلید امنیتی رسمی داکر
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

# ۲. اضافه کردن مخزن به لیست منابع
echo \
  "deb [arch="$(dpkg --print-architecture)" signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  "$(. /etc/os-release && echo "$VERSION_CODENAME")" stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# ۳. نصب بسته‌های داکر
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# ۴. فعال‌سازی و بررسی اجرای داکر
sudo systemctl enable docker
sudo systemctl start docker
docker --version
docker compose version
```

---

## ۴. کلون کردن پروژه

پروژه را داخل مسیر `/opt` یا دایرکتوری دلخواه دریافت کنید:

```bash
cd /opt
sudo git clone https://github.com/ArianFR/telegram-store-bot.git storebot
cd storebot
```

ایجاد پوشه‌های داده و آپلودها با دسترسی کامل:
```bash
mkdir -p data uploads/products uploads/receipts
sudo chmod -R 775 data uploads
```

---

## ۵. تنظیم فایل پیکربندی محیطی (.env)

یک کپی از نمونه فایل تنظیمات ایجاد کنید:
```bash
cp .env.example .env
nano .env
```

مقادیر زیر را مطابق با اطلاعات خود تکمیل کنید:

```ini
# ===============================================
# ۱. پیکربندی ربات تلگرام
# ===============================================
# توکن دریافتی از @BotFather
BOT_TOKEN=1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567

# شناسه عددی تلگرام ادمین‌ها (با کاما جدا شوند)
ADMIN_IDS=123456789,987654321

# ===============================================
# ۲. پیکربندی سوپرگروه و ۶ تاپیک‌ تخصصی گزارشات
# ===============================================
# شناسه سوپرگروه گزارشات (با 100- شروع می‌شود)
SUPERGROUP_ID=-1001234567890

# شناسه‌های تاپیک‌ها (عدد 0 بگذارید تا با دستور /setup_topics خودکار با آیکون ساخته شوند)
TOPIC_ORDERS_ID=0
TOPIC_RECEIPTS_ID=0
TOPIC_INVENTORY_ID=0
TOPIC_ACTIVE_ORDERS_ID=0
TOPIC_BACKUPS_ID=0
TOPIC_USERS_ID=0

# ===============================================
# ۳. سیستم بازاریابی، رفرال و باشگاه مشتریان
# ===============================================
# درصد پاداش معرف از سفارش‌های زیرمجموعه:
DEFAULT_REFERRAL_REWARD_PERCENT=5.0
# سقف سفارش‌های مشمول پورسانت (مثلاً ۱ یعنی فقط سفارش اول):
DEFAULT_REFERRAL_ORDER_LIMIT=1

# ===============================================
# ۴. پیکربندی پایگاه داده و کشینگ
# ===============================================
# دیتابیس پیش‌فرض SQLite (سبک و بدون نیاز به سرویس جانبی):
DATABASE_URL=sqlite+aiosqlite:///./data/store.db
# یا دیتابیس PostgreSQL (اختیاری):
# DATABASE_URL=postgresql+asyncpg://store_user:store_password@postgres:5432/store_db

# کشینگ و تسریع سرور با Redis:
REDIS_URL=redis://redis:6379/0

# ===============================================
# ۵. وب‌پنل مدیریت و مینی‌اپ تلگرام (TMA)
# ===============================================
# هاست و پورت وب (روی 0.0.0.0 و 8000 بماند)
WEB_HOST=0.0.0.0
WEB_PORT=8000

# آدرس دامنه اینترنتی فروشگاه و مینی‌اپ (حتماً با https)
WEBAPP_URL=https://shop.yourdomain.com

# مشخصات ورود به وب‌پنل مدیریت (/admin/login)
WEB_ADMIN_USERNAME=admin
WEB_ADMIN_PASSWORD=YourStrongPasswordHere_123!

# کلید سکرت امنیتی جهت رمزنگاری نشست‌ها (یک رشته رندوم طولانی ۳۲+ کاراکتری)
SECRET_KEY=supersecretkey-change-me-in-production-123456789

# ===============================================
# ۶. وب‌سایت فروشگاهی مستقل و تنظیمات سئو (SEO)
# ===============================================
# نام فروشگاه جهت نمایش در هدر و اسکیماهای گوگل:
STORE_NAME=پت‌شاپ آنلاین مانلی

# متن متای سئو برای توضیحات گوگل:
STORE_DESCRIPTION=مرجع تخصصی خرید آنلاین غذا و ملزومات حیوانات خانگی با ضمانت اصالت کالا و ارسال سریع

# تلفن و نشانی فروشگاه جهت نمایش در فوتر و اسکیما:
STORE_PHONE=021-12345678
STORE_ADDRESS=تهران، سعادت‌آباد

# دامنه مجزای سایت فروشگاه (در صورت تفکیک از ربات):
STOREFRONT_DOMAIN=shop.yourdomain.com
STOREFRONT_URL=https://shop.yourdomain.com

# دامنه مجزای پنل مدیریت و ربات (در صورت تفکیک):
ADMIN_DOMAIN=bot.yourdomain.com

# ===============================================
# ۷. فرمول قیمت‌گذاری و موتور نرخ ارز
# ===============================================
# نرخ دلار رزرو در صورت قطعی موقت اینترنت (تومان)
DEFAULT_USD_RATE=95000

# درصد سود کلی فروشگاه روی کالاها (٪)
DEFAULT_MARGIN_PERCENT=15.0

# هزینه ثابت بسته‌بندی به ازای هر سفارش (تومان)
DEFAULT_FIXED_FEE=20000

# ساعت و دقیقه استعلام و آپدیت خودکار روزانه قیمت‌ها (مثلاً ۰۹:۳۰ صبح)
DAILY_UPDATE_HOUR=9
DAILY_UPDATE_MINUTE=30

# ===============================================
# ۸. یکپارچه‌سازی با ووکامرس / وردپرس (اختیاری)
# ===============================================
WOOCOMMERCE_ENABLED=false
WOOCOMMERCE_URL=https://yourdomain.com
WOOCOMMERCE_CONSUMER_KEY=ck_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
WOOCOMMERCE_CONSUMER_SECRET=cs_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
WOOCOMMERCE_SYNC_PRICES_TO_WC=true
WOOCOMMERCE_USD_META_KEY=_usd_price
WOOCOMMERCE_WEBHOOK_SECRET=your_webhook_secret_key_here
```

> 💾 کلیدهای `Ctrl + O` و سپس `Enter` را برای ذخیره و `Ctrl + X` را برای خروج از `nano` بزنید.

---

## ۶. تنظیم دامنه و SSL (Nginx + Certbot) - پشتیبانی از تک‌دامنه یا دو دامنه مجزا

سیستم از دو حالت آدرس‌دهی به صورت کاملاً خودکار پشتیبانی می‌کند:
- **حالت ۱ (یک دامنه یا ساب‌دامنه مشترک)**: مثلاً `shop.yourdomain.com` که در آن:
  - صفحه اصلی `/` سایت فروشگاهی سئو شده برای تمام کاربران وب است.
  - مسیر `/admin` پنل مدیریت و `/webapp` مینی‌اپ تلگرام است.
- **حالت ۲ (دو دامنه یا ساب‌دامنه مجزا - پیشنهادی)**: مثلاً `maneli.pet` (یا `shop.maneli.pet`) برای سایت عمومی فروشگاهی و `bot.maneli.pet` برای ربات و پنل مدیریت:
  - کاربران با باز کردن `bot.maneli.pet` خودکار به `/admin/dashboard` هدایت می‌شوند.
  - کاربران با باز کردن `shop.maneli.pet` صفحه اصلی شیک فروشگاه را می‌بینند.

### الف) نصب Nginx و Certbot:
```bash
sudo apt install -y nginx certbot python3-certbot-nginx
```

### ب) ایجاد کانفیگ Nginx:
فایل کانفیگ Nginx را باز کنید:
```bash
sudo nano /etc/nginx/sites-available/storebot.conf
```

**اگر یک دامنه دارید (مثلاً `bot.maneli.pet`):**
```nginx
server {
    server_name bot.maneli.pet;

    client_max_body_size 50M;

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

**اگر دو دامنه یا ساب‌دامنه مجزا دارید (مثلاً `shop.maneli.pet` برای سایت فروشگاه و `bot.maneli.pet` برای پنل/ربات):**
```nginx
server {
    server_name shop.maneli.pet bot.maneli.pet;

    client_max_body_size 50M;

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

فعال‌سازی کانفیگ در Nginx:
```bash
sudo ln -s /etc/nginx/sites-available/storebot.conf /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

### ج) دریافت رایگان گواهی SSL از Let's Encrypt:
برای یک دامنه:
```bash
sudo certbot --nginx -d bot.maneli.pet
```
یا برای دو دامنه به صورت همزمان:
```bash
sudo certbot --nginx -d shop.maneli.pet -d bot.maneli.pet
```
*(تمدید گواهینامه خودکار از طریق کران‌جاب Certbot در سرور انجام می‌شود).*

### د) متغیرهای محیطی در `.env` (یا تنظیم در پنل وب > تنظیمات > وب‌سایت فروشگاهی):
```env
# دامنه اختصاصی سایت فروشگاهی (اختیاری):
STOREFRONT_DOMAIN=shop.maneli.pet
STOREFRONT_URL=https://shop.maneli.pet

# دامنه پنل مدیریت و وب‌اپ (اختیاری):
ADMIN_DOMAIN=bot.maneli.pet
```

---

## ۷. اجرای پروژه با داکر کامپوز

اکنون به پوشه پروژه برگشته و ایمیج را بسازید و اجرا کنید:

```bash
cd /opt/storebot
docker compose up -d --build
```

### بررسی وضعیت کانتینر:
```bash
docker compose ps
```
خروجی باید وضعیت کانتینر `telegram_store_app` را به صورت `Up (healthy)` نشان دهد.

### مشاهده لاگ‌های اجرای ربات و وب:
```bash
docker compose logs -f
```
در لاگ‌ها پیام‌های زیر را مشاهده خواهید کرد:
```text
[INFO] Database initialized successfully.
[INFO] Scheduler started with jobs: Daily USD at 09:30, Daily Report at 23:55
[INFO] Bot started polling successfully.
```

---

## ۸. تنظیم مینی‌اپ در تلگرام (@BotFather)

برای اینکه دکمه مینی‌اپ در تلگرام برای تمام مشتریان ظاهر شود:

1. در تلگرام وارد ربات **[@BotFather](https://t.me/botfather)** شوید.
2. دستور `/mybots` را ارسال کرده و ربات خود را انتخاب کنید.
3. گزینه **Bot Settings** و سپس **Menu Button** را بزنید.
4. گزینه **Configure menu button** را انتخاب کنید.
5. لینک مینی‌اپ خود را ارسال کنید:
   ```text
   https://shop.yourdomain.com/webapp
   ```
6. عنوان دکمه را وارد کنید، مثلاً: `🛍 ورود به فروشگاه` یا `🛍 Open Store`.
7. همچنین می‌توانید با دستور `/newapp` یک شورت‌کات وب‌اپلیکیشن مستقل (مانند `t.me/YourBot/shop`) بسازید.

---

## ۹. تنظیم سوپرگروه گزارشات و مباحث (۶ تاپیک اختصاصی)

۱. یک گروه تلگرامی بسازید.
۲. از تنظیمات گروه (Group Settings) گزینه **Topics** (مباحث/تاپیک‌ها) را فعال کنید تا گروه به **Supergroup** تبدیل شود.
۳. ربات خود را به گروه اضافه کرده و دسترسی **Administrator** (مدیر با دسترسی ساخت و مدیریت تاپیک‌ها) به آن بدهید.
۴. آیدی عددی سوپرگروه را پیدا کنید (برای مثال با فرستادن یک پیام در گروه و فوروارد به ربات @userinfobot یا @rawdatabot - آیدی‌های سوپرگروه همگی با `100-` شروع می‌شوند، مثلاً `-1002345678901`).
۵. آیدی را در فایل `.env` در متغیر `SUPERGROUP_ID` قرار دهید (یا از طریق وب‌پنل در صفحه `/admin/settings` وارد و ذخیره کنید).
۶. در سوپرگروه دستور `/setup_topics` را بفرستید.
۷. ربات فوراً **۶ تاپیک رسمی** زیر را به همراه آیکون‌ها به طور خودکار ایجاد می‌کند:
   - 🛒 **سفارشات و گزارش‌های فروش**: گزارش آنی خرید از ربات، سایت فروشگاهی و مینی‌اپ.
   - 💳 **فیش‌های واریزی و حسابداری**: نمایش تصویر فیش کارت به کارت مشتری با دکمه‌های شیشه‌ای «✅ تایید فیش» و «❌ رد فیش».
   - 🚚 **سفارش‌های فعال و ارسال**: مدیریت مرسولات پستی و پیک با دکمه «🚚 اعلام ارسال شد» توسط اعضای تیم انبار.
   - ⚠️ **هشدار موجودی و انبار**: هشدار اتمام موجودی و کسر خودکار کالاها.
   - 💾 **بکاپ‌های پایگاه داده**: ارسال خودکار فایل فشرده پایگاه داده هر شب ساعت ۲۳:۵۸ به صورت خودکار.
   - 👥 **کاربران، احراز هویت و باشگاه مشتریان**: گزارش ثبت‌نام کاربران جدید، تخصیص پورسانت‌های رفرال و شارژ کیف پول.

---

## ۱۰. دستورات مدیریتی، بروزرسانی و لاگ‌ها

### بروزرسانی سریع کدها از گیت‌هاب (پیشنهادی):
هنگام اضافه شدن امکانات جدید به پروژه، کافی است دستورات زیر را روی سرور اجرا کنید:
```bash
cd /opt/telegram-store-bot-main  # یا مسیر پوشه پروژه در سرور
git pull origin main
docker compose up -d --build
```

### مشاهده لاگ‌های زنده کانتینر:
```bash
docker compose logs -f --tail=100
```
یا مشاهده اختصاصی لاگ‌های اپلیکیشن پایتون:
```bash
docker compose logs -f telegram_store_app
```

### وضعیت کانتینرها:
```bash
docker compose ps
```

### ری‌استارت کانتینرها:
```bash
docker compose restart
```

### توقف و اجرای مجدد:
```bash
docker compose down
docker compose up -d
```

### محل نگهداری داده‌ها و بکاپ‌ها:
داده‌ها و تصاویر روی دیسک هاست شما پایدار (Persistent) هستند و با آپدیت داکر حذف نمی‌شوند:
- فایل دیتابیس: `./data/store.db`
- تصاویر محصولات و فیش‌های واریزی: `./uploads/`
- فایل‌های فشرده بکاپ شبانه: `./data/backups/`

---

## ۱۱. عیب‌یابی و رفع خطاهای متداول (Troubleshooting)

### ۱. رفع اخطار حافظه ردیس (Memory overcommit warning):
اگر در لاگ کانتینر ردیس اخطار `WARNING Memory overcommit must be enabled` را مشاهده کردید:
```bash
sudo sysctl vm.overcommit_memory=1
echo "vm.overcommit_memory = 1" | sudo tee -a /etc/sysctl.conf
```

### ۲. رفع خطای امنیتی SSL / Not Secure در مرورگر:
- بررسی کنید که نام دامنه دقیقاً بدون غلط املایی در فایل `/etc/nginx/sites-available/storebot.conf` قرار داشته باشد.
- مطمئن شوید DNS دامنه روی کلودفلر تنظیم شده و پروکسی کلودفلر یا روی DNS Only باشد یا SSL روی حالت Full (Strict) قرار داشته باشد.
- جهت دریافت یا بازسازی مجدد گواهی معتبر Let's Encrypt دستور زیر را بزنید:
  ```bash
  sudo certbot --nginx -d shop.yourdomain.com -d bot.yourdomain.com
  sudo nginx -t && sudo systemctl reload nginx
  ```

### ۳. خطای ۵۰۲ Bad Gateway در Nginx:
- بررسی کنید که کانتینر اپ بالا باشد:
  ```bash
  docker compose ps
  ```
- بررسی کنید پورت ۸۰۰۰ سیستم پاسخگو باشد:
  ```bash
  curl -I http://127.0.0.1:8000/
  ```
- در صورت بروز مشکل لاگ خطای پایتون را بخوانید:
  ```bash
  docker compose logs -f --tail=50 telegram_store_app
  ```

### ۴. ربات به پیام‌ها پاسخ نمی‌دهد:
- توکن ربات را در فایل `.env` بررسی کنید: `nano .env`
- مطمئن شوید نمونه دیگری از ربات در کامپیوتر شخصی شما روشن نباشد (تداخل Polling تلگرام).

### ۵. اتصال به ووکامرس (WooCommerce) برقرار نمی‌شود:
- ساختار پیوندهای یکتا در وردپرس (تنظیمات > پیوندهای یکتا) باید روی «نام نوشته» باشد.
- آدرس سایت وردپرس حتماً با `https://` شروع شود.
- اگر هاست وردپرس هدر Basic Auth را فیلتر می‌کند، سیستم به طور خودکار از حالت دوم (Query Parameters Auth) استفاده می‌کند.

---

🎉 **تبریک! فروشگاه تلگرامی، وب‌سایت سئو شده و وب‌پنل مدیریت شما اکنون به صورت ۲۴/۷ روی سرور در حال اجرا است.**
