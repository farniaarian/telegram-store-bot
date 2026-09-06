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
# ۲. پیکربندی سوپرگروه و تاپیک‌های گزارشات
# ===============================================
# شناسه سوپرگروه گزارشات (با 100- شروع می‌شود)
SUPERGROUP_ID=-1001234567890

# شناسه‌های تاپیک‌ها (عدد 0 بگذارید تا با دستور /setup_topics خودکار ساخته شوند)
TOPIC_ORDERS_ID=0
TOPIC_RECEIPTS_ID=0
TOPIC_INVENTORY_ID=0
TOPIC_ACTIVE_ORDERS_ID=0
TOPIC_BACKUPS_ID=0

# ===============================================
# ۳. پیکربندی پایگاه داده
# ===============================================
# دیتابیس پیش‌فرض SQLite (بدون نیاز به نصب سرویس اضافی):
DATABASE_URL=sqlite+aiosqlite:///./data/store.db
# یا دیتابیس PostgreSQL (در صورت تمایل):
# DATABASE_URL=postgresql+asyncpg://store_user:store_password@postgres:5432/store_db

# کشینگ و تسریع سرور با Redis:
REDIS_URL=redis://redis:6379/0

# ===============================================
# ۴. وب‌پنل مدیریت و مینی‌اپ تلگرام (TMA)
# ===============================================
# هاست و پورت وب (روی 0.0.0.0 و 8000 بماند)
WEB_HOST=0.0.0.0
WEB_PORT=8000

# آدرس دامنه اینترنتی فروشگاه و مینی‌اپ (حتماً با https)
WEBAPP_URL=https://shop.yourdomain.com

# مشخصات ورود به وب‌پنل مدیریت
WEB_ADMIN_USERNAME=admin
WEB_ADMIN_PASSWORD=YourStrongPasswordHere_123!

# کلید سکرت امنیتی جهت رمزنگاری نشست‌ها (یک رشته رندوم طولانی بگذارید)
SECRET_KEY=supersecretkey-change-me-in-production-123456789

# ===============================================
# ۵. فرمول قیمت‌گذاری و موتور نرخ ارز
# ===============================================
# نرخ دلار رزرو در صورت قطعی اینترنت (تومان)
DEFAULT_USD_RATE=95000

# درصد سود کلی فروشگاه روی کالاها (٪)
DEFAULT_MARGIN_PERCENT=15.0

# هزینه ثابت بسته‌بندی به ازای هر سفارش (تومان)
DEFAULT_FIXED_FEE=20000

# ساعت و دقیقه استعلام و آپدیت خودکار روزانه قیمت‌ها (مثلاً ۰۹:۳۰ صبح)
DAILY_UPDATE_HOUR=9
DAILY_UPDATE_MINUTE=30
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

## ۹. تنظیم سوپرگروه گزارشات

1. یک گروه تلگرامی بسازید.
2. از تنظیمات گروه گزینه **Topics** (مباحث/تاپیک‌ها) را فعال کنید تا گروه به **Supergroup** تبدیل شود.
3. ربات خود را به گروه اضافه کرده و دسترسی **Administrator** (مدیر با دسترسی ساخت و مدیریت تاپیک‌ها) به آن بدهید.
4. آیدی عددی سوپرگروه را پیدا کنید (برای مثال با فرستادن یک پیام و فوروارد به ربات @userinfobot یا @rawdatabot - آیدی‌های سوپرگروه همگی با `100-` شروع می‌شوند، مثلاً `-1002345678901`).
5. آیدی را در فایل `.env` در متغیر `SUPERGROUP_ID` قرار دهید (یا از طریق وب‌پنل در صفحه `/admin/settings` وارد و ذخیره کنید).
6. در سوپرگروه دستور `/setup_topics` را بفرستید.
7. ربات فوراً ۵ تاپیک زیر را به طور خودکار ایجاد می‌کند:
   - 🛒 **سفارشات و گزارش‌های فروش**
   - 💳 **فیش‌های واریزی و حسابداری** (همراه با دکمه تایید/رد فیش)
   - 🚚 **سفارش‌های فعال و ارسال** (با دکمه اعلام ارسال شد توسط اعضای گروه)
   - ⚠️ **هشدار موجودی و انبار**
   - 💾 **بکاپ‌های پایگاه داده** (ارسال خودکار فایل فشرده دیتابیس هر شب ساعت ۲۳:۵۸)

---

## ۱۰. دستورات مدیریتی و بروزرسانی

### مشاهده لاگ‌های زنده کانتینر:
```bash
cd /opt/storebot
docker compose logs -f --tail=100
```

### ری‌استارت سرویس:
```bash
docker compose restart
```

### توقف و راه‌اندازی مجدد:
```bash
docker compose down
docker compose up -d
```

### دریافت آخرین آپدیت‌های کد از گیت‌هاب:
```bash
cd /opt/storebot
git pull origin main
docker compose up -d --build
```

### تهیه نسخه پشتیبان دستی از دیتابیس:
فایل‌های پایگاه داده و آپلودها به طور امن روی هاست نگهداری می‌شوند:
- دیتابیس: `/opt/storebot/data/store.db`
- تصاویر فیش‌ها و محصولات: `/opt/storebot/uploads/`
- بکاپ‌های اتوماتیک شبانه: `/opt/storebot/data/backups/`

همچنین در وب‌پنل بخش تنظیمات دکمه «تهیه نسخه پشتیبان امن» تعبیه شده است.

---

## ۱۱. عیب‌یابی (Troubleshooting)

### ۱. ربات به پیام‌ها پاسخ نمی‌دهد:
- توکن ربات را در فایل `.env` بررسی کنید: `nano /opt/storebot/.env`
- مطمئن شوید نمونه دیگری از ربات در کامپیوتر شخصی یا سرور دیگر روشن نباشد (تداخل Polling).
- لاگ‌ها را بررسی کنید: `docker compose logs app`

### ۲. صفحه مینی‌اپ در تلگرام باز نمی‌شود (صفحه سفید یا خطای اتصال):
- بررسی کنید که آیا دامنه شما با `https://` در مرورگر بدون خطای امنیتی باز می‌شود یا خیر.
- مطمئن شوید Nginx در حال اجراست: `sudo systemctl status nginx`
- پورت ۸۰۰۰ داکر با Nginx در ارتباط باشد: `curl http://127.0.0.1:8000/webapp`

### ۳. فیش واریزی در سوپرگروه ارسال نمی‌شود:
- ربات حتماً باید **ادمین (Admin)** گروه باشد.
- دسترسی `Manage Topics` (مدیریت تاپیک‌ها) و `Post Messages` باید فعال باشد.
- آیدی سوپرگروه منفی باشد (مانند `-100...`).

---

🎉 **تبریک! فروشگاه تلگرامی داکرایز شده، مینی‌اپ و وب‌پنل شما اکنون به صورت ۲۴/۷ روی سرور اوبونتو در حال اجرا است.**
