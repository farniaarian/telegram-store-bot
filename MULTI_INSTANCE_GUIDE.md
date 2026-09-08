# 🏢 راهنمای استقرار چند فروشگاه مستقل روی یک سرور (Multi-Instance Deployment Guide)

این راهنما معماری، شیوه پیکربندی بدون تداخل پورت، و روش راه‌اندازی چندین فروشگاه کاملاً مستقل (با برند، ربات تلگرام، دیتابیس و دامنه‌های مجزا) را بر روی یک سرور اوبونتو به صورت گام‌به‌گام توضیح می‌دهد.

---

## ۱. چرا معماری «کانتینر اختصاصی برای هر فروشگاه» بهترین راهکار است؟

1. **انزوای کامل داده‌ها (Data Isolation):**
   هر فروشگاه دیتابیس (SQLite یا Postgres)، فایل‌های آپلودی و سشن‌های ادمین کاملاً مستقل خود را دارد. اطلاعات مشتریان یا دسترسی‌های یک فروشگاه هیچ‌گونه ارتباطی با فروشگاه دیگر ندارد.
2. **اتصال مستقل به تلگرام (Dedicated Bot Polling):**
   طبق معماری رسمی تلگرام، هر ربات یک `BOT_TOKEN` اختصاصی دارد و حلقه Polling یا Webhook مخصوص به خود را در پس‌زمینه اجرا می‌کند.
3. **بروزرسانی و نگهداری مستقل (Zero Downtime for Others):**
   تغییر دادن، ری‌استارت یا توقف یک فروشگاه هیچ تاثیری روی سایر فروشگاه‌های فعال سرور نمی‌گذارد.
4. **برندینگ و ارز ۱۰۰٪ متغیر (Fully Variable):**
   نیازی به برنچ جدید Git نیست! تمام جزئیات (نام، لوگو، فاوآیکون، رنگ سازمانی، واحد پولی، متن خوش‌آمدگویی ربات و اطلاعات تماس) از طریق فایل `.env` و پنل مدیریت تحت وب (`/admin/storefront`) قابل تغییر است.

---

## ۲. راهکار جلوگیری قطعی از تداخل پورت‌ها (Zero Port Conflict)

در معماری پیاده‌سازی شده در این پروژه:

### الف) حذف تداخل پورت ردیس (Redis Port Decoupled)
در حالت عادی اگر چند کانتینر ردیس پورت `6379:6379` را به هاست متصل کنند، سیستم با خطای `port already in use` مواجه می‌شود.
در این پروژه، ردیس **فقط در شبکه داخلی مجازی داکر** (`redis:6379`) فعال است و پورت هاست را اشغال نمی‌کند. بنابراین می‌توانید ۱۰ها فروشگاه با ردیس مستقل را بدون هیچ تداخلی اجرا کنید.

### ب) پورت وب ایزوله روی لوکال‌هاست (`127.0.0.1:PORT:8000`)
به جای باز کردن پورت‌ها روی اینترنت عمومی (`0.0.0.0`)، هر فروشگاه روی یک پورت محلی اختصاصی به لوکال‌هاست بایند می‌شود:
- فروشگاه اول (`store1`): پورت داخلی `8001` ⬅️ `127.0.0.1:8001:8000`
- فروشگاه دوم (`store2`): پورت داخلی `8002` ⬅️ `127.0.0.1:8002:8000`
- فروشگاه سوم (`store3`): پورت داخلی `8003` ⬅️ `127.0.0.1:8003:8000`

### ج) جلوگیری از تداخل نام کانتینرها با `COMPOSE_PROJECT_NAME`
در فایل `docker-compose.yml` نام کانتینرها به صورت `${COMPOSE_PROJECT_NAME}_app` و `${COMPOSE_PROJECT_NAME}_redis` تعریف شده است. بنابراین هر فروشگاه کانتینرهای اختصاصی خود را دارد (`store1_app`, `store2_app`, ...).

---

## ۳. معماری هدایت دامنه با Nginx (Reverse Proxy)

وب‌سرور اصلی سرور (Nginx) روی پورت‌های استاندارد `80` و `443` (SSL) به درخواست‌های اینترنت گوش می‌دهد و بر اساس نام دامنه، ترافیک را به پورت محلی مربوطه ارسال می‌کند:

```mermaid
graph TD
    Client1[مشتری فروشگاه ۱: shop1.com] -->|HTTPS 443| Nginx[Master Nginx Reverse Proxy]
    Client2[مشتری فروشگاه ۲: shop2.com] -->|HTTPS 443| Nginx

    Nginx -->|proxy_pass http://127.0.0.1:8001| Container1[کانتینر فروشگاه ۱: store1_app]
    Nginx -->|proxy_pass http://127.0.0.1:8002| Container2[کانتینر فروشگاه ۲: store2_app]

    Container1 --> Redis1[(ردیس داخلی ۱)]
    Container2 --> Redis2[(ردیس داخلی ۲)]
```

---

## ۴. راه‌اندازی فروشگاه جدید در ۶۰ ثانیه با اسکریپت خودکار

یک اسکریپت آماده در مسیر `scripts/create_store_instance.sh` قرار داده شده است.

### دستور ساخت فروشگاه جدید:
```bash
# ساختار: ./scripts/create_store_instance.sh <نام_فروشگاه> <پورت_داخلی> [دامنه]
./scripts/create_store_instance.sh perfume_shop 8002 perfume.yourdomain.com
```

### این اسکریپت به صورت خودکار:
1. دایرکتوری مجزا در `/opt/stores/perfume_shop` می‌سازد.
2. فایل‌های پروژه را کپی می‌کند.
3. فایل `.env` اختصاصی با پورت `8002`، کلید رمزنگاری منحصربه‌فرد، نام کانتینر `perfume_shop` و دیتابیس مستقل تولید می‌کند.
4. کانفیگ آماده Nginx را در خروجی ترمینال نمایش می‌دهد.

---

## ۵. تنظیم Nginx و صدور گواهی رایگان SSL

برای هر دامنه‌ای که تعریف می‌کنید، یک فایل کانفیگ در مسیر `/etc/nginx/sites-available/` بسازید:

```bash
sudo nano /etc/nginx/sites-available/perfume_shop.conf
```

محتوای فایل (با پورت مربوط به همان فروشگاه، مثلاً 8002):
```nginx
server {
    listen 80;
    server_name perfume.yourdomain.com;

    client_max_body_size 25M;

    location / {
        proxy_pass http://127.0.0.1:8002;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 90;
    }
}
```

فعال‌سازی کانفیگ و صدور رایگان گواهی HTTPS:
```bash
sudo ln -s /etc/nginx/sites-available/perfume_shop.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d perfume.yourdomain.com
```

---

## ۶. اجرای فروشگاه و استارت داکر

وارد دایرکتوری فروشگاه جدید شوید:
```bash
cd /opt/stores/perfume_shop

# ۱. توکن ربات تلگرام جدید را در فایل .env وارد کنید:
nano .env

# ۲. اجرای سرویس‌ها در پس‌زمینه:
docker compose up -d --build

# ۳. مشاهده لاگ‌ها و اطمینان از عملکرد:
docker compose logs -f app
```

---

## ۷. دستورات سریع مدیریت چند فروشگاه روی سرور

| عملیات | دستور |
| :--- | :--- |
| **مشاهده وضعیت تمام کانتینرها** | `docker ps` |
| **مشاهده مصرف رم و پردازنده** | `docker stats` |
| **ری‌استارت یک فروشگاه خاص** | `cd /opt/stores/perfume_shop && docker compose restart` |
| **مشاهده لاگ لحظه‌ای ربات** | `cd /opt/stores/perfume_shop && docker compose logs -f app` |
| **توقف موقت یک فروشگاه** | `cd /opt/stores/perfume_shop && docker compose stop` |
| **بروزرسانی کدها برای یک فروشگاه** | `cd /opt/stores/perfume_shop && docker compose up -d --build` |
