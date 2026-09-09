# 🛍️ Enterprise Omnichannel E-Commerce Ecosystem
### Telegram Bot + Telegram Mini App (TMA) + SEO Web Storefront + Admin Dashboard + WooCommerce Sync

[![Python Version](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://python.org)
[![Framework](https://img.shields.io/badge/Framework-FastAPI%20%7C%20Aiogram%203-009688.svg)](https://fastapi.tiangolo.com/)
[![Database](https://img.shields.io/badge/Database-SQLite%20Async%20%7C%20SQLAlchemy%202.0-red.svg)](https://sqlalchemy.org)
[![Cache](https://img.shields.io/badge/Cache-Redis%207-dc382d.svg)](https://redis.io)
[![Container](https://img.shields.io/badge/Docker-Compose%20Ready-2496ed.svg)](https://docker.com)
[![Tests](https://img.shields.io/badge/Tests-65%20Passed%20(100%25)-success.svg)](tests/)
[![Status](https://img.shields.io/badge/Status-Production%20Ready-brightgreen.svg)]()

> 🇮🇷 **[مستندات فارسی (README.md)](README.md)** | 🐧 **[Ubuntu Server Deployment Guide (UBUNTU_DEPLOYMENT_GUIDE.md)](UBUNTU_DEPLOYMENT_GUIDE.md)** | 📑 **[Executive Technical Proposal (PLATFORM_PROPOSAL.md)](PLATFORM_PROPOSAL.md)**

---

## 🌟 Platform Overview

This platform is a unified, high-performance **Omnichannel E-Commerce Ecosystem** engineered with modern asynchronous Python (FastAPI & Aiogram 3). It integrates all sales channels under a single centralized asynchronous database and management dashboard:
1. **Interactive Telegram Storefront Bot**
2. **Luxury Glassmorphism Telegram Mini App (TMA SPA)**
3. **Standalone SEO-Engineered Web Storefront** with Google Schema.org and Open Graph
4. **Admin Storefront Manager** for real-time no-code website customization
5. **Multi-Role RBAC Admin Web Dashboard**
6. **Operational Telegram Supergroup with 6 Automated Forum Topics**
7. **Bidirectional Peer-to-Peer WooCommerce (WordPress) Synchronization**

---

## 🚀 Key Modules & Capabilities

### 1. 🤖 Telegram Storefront Bot (Aiogram 3 FSM)
- **Product Catalog & Category Tree**: High-resolution image galleries, rich descriptions, live pricing, and stock status.
- **Smart Search (`/search <query>`)**: Instant matching across title, brand, description, and hashtags.
- **Brand & Tag Filters**: Filter products by manufacturer or specialized tags (#dog_food, #cat_litter).
- **Interactive Cart**: Increment/decrement quantities, delete items, and preview live invoices.
- **3-Currency Switcher (`/currency`)**: Switch instantly between **Iranian Toman (IRT)**, **US Dollar ($)**, and **Euro (€)**.
- **Checkout State Machine**: Customer address input, automated Round-Robin card/account assignment with click-to-copy, and direct receipt photo upload.
- **Order Tracking & Re-upload (`/myorders`)**: Status badges, courier/postal tracking codes, and instant receipt re-upload upon rejection.
- **In-Telegram Admin (`/admin`)**: Quick sales stats, pending receipt approval, and stock alerts inside Telegram.

### 2. 📱 Telegram Mini App (TMA SPA)
- **Dark Luxury Glassmorphism UI** with smooth animations and Telegram Haptic Feedback.
- **Instant Live Search**: Real-time product card filtering as the user types.
- **Variable Products Modal**: Select flavor, size, and weight with real-time price calculation and variant stock validation.
- **Header Currency Switcher**: 3-pill toggle `[ IRT | USD | EUR ]` converting all catalog prices and shipping fees instantly.
- **Order Tracking Drawer**: Postal tracking drawer with copy button and postal portal link; Courier tracking drawer with driver phone and direct `tel:` call button.
- **Direct Receipt Upload**: Upload bank slip photos directly from mobile camera or gallery without leaving Telegram.

### 3. 🌐 Standalone Public SEO Web Storefront
- **Ultra-Fast Server-Side Rendering (SSR Jinja2)**.
- **Google Schema.org Rich Data**: Pre-configured JSON-LD schemas for `Product`, `Organization`, and `BreadcrumbList` for Google ranking.
- **Social Media Open Graph & Twitter Cards**: Beautiful previews when sharing product links in WhatsApp, Telegram, or Twitter.
- **Dedicated Pages**:
  - Homepage with hero banner, category slider, featured, and popular items.
  - Catalog page (`/products`) with sorting by price and popularity.
  - Category pages (`/category/{id}`) and dedicated Brand pages (`/brand/{name}`).
  - Product page (`/product/{slug}`), Cart (`/cart`), Checkout (`/checkout`), and Tracking (`/track`).
- **Dynamic Sitemap (`/sitemap.xml`) and Crawler Directives (`/robots.txt`)**.

### 4. 🎨 Admin Storefront Manager (`/admin/storefront`)
- Dynamically customize hero banner, headline, subtitle, action buttons, and icons in real time without writing code.
- Manage top Announcement Bar for sales campaigns.
- Set brand identity, contact phone, physical address, and social links (Instagram, Telegram, WhatsApp).
- Customize 4 Trust Feature badges (Fast Delivery, 100% Authentic, Secure Payment, 24/7 Support).
- Inject custom CSS or tracking scripts (Google Analytics, Metrika).

### 5. 👥 Staff Supergroup Operations (6 Automated Forum Topics)
The bot organizes warehouse, accounting, and sales operations across 6 dedicated topics in Telegram:
1. 🛒 **Orders & Sales Reports**: Instant invoice notifications on new purchases + nightly sales report at 23:55.
2. 💳 **Payment Receipts & Accounting**: Customer slip photo, order summary, and automatic account-owner tagging with `✅ Approve Receipt` and `❌ Reject Receipt` inline buttons.
3. 🚚 **Active Orders & Shipping**: Packaging cards with delivery details and `[📦 Mark as Dispatched]` button for warehouse staff.
4. ⚠️ **Stock & Inventory Alerts**: Automated warnings when product stock falls below critical thresholds or reaches zero.
5. 💾 **Database Backups**: Encrypted database zip backups sent automatically every night at 23:58.
6. 👥 **Users & Loyalty Club**: Registration logs, referral attribution, and wallet cashback notices.

### 6. 💵 Live Multi-Currency Pricing Engine
- Live USDT/USD rates queried automatically from Nobitex public API.
- Dynamic pricing formula:
  $$\text{Final Price (IRT)} = \Big(\text{Base USD Price} \times \text{Live USD Rate} \times (1 + \frac{\text{Margin \%}}{100})\Big) + \text{Fixed Packaging Fee}$$
- Nightly cron scheduler recalibrating all catalog prices every morning at 09:30 AM.
- Instant recalculate button in Admin Web Panel.

### 7. 🔄 Round-Robin Multi-Currency Payment Accounts
- 4 account categories: Iranian Shetab Cards (IRT), PayPal (USD & EUR), Visa Cards (USD & EUR), and MasterCard (USD & EUR).
- Fair distribution based on least recent usage (`last_used_at`) preventing account transaction volume caps.
- Dedicated account owner assignment (`assigned_telegram_user`) automatically tagged under payment slips.

### 8. 🤝 Bidirectional Peer-to-Peer WooCommerce Sync
- Symmetrical 2-way sync: Products created/updated in bot appear in WooCommerce; products added in WooCommerce sync to bot via webhook.
- Shared inventory: Order placement in bot deducts WooCommerce stock and vice-versa.
- Secure HMAC-SHA256 signature verification (`WOOCOMMERCE_WEBHOOK_SECRET`) and native ping test handling.
- Daily automatic price sync pushing new Toman prices to WooCommerce every morning at 09:30 AM.

### 9. 🎁 Affiliate, Referral & Loyalty Wallet
- Custom referral deep links (`/start ref_...`) for every customer.
- Automated cash rewards credited to referrer and referee wallets upon first successful order.
- Seamless wallet checkout allowing full or partial payments.

### 10. 📊 22-Column Full Catalog & 16-Column Fast Import
- Full Excel (`.xlsx`) & `.csv` bulk importer/exporter.
- Comprehensive support for simple, variable, and variation items with attributes.
- Live Excel data export for orders, products, and users.

---

## 🛠 Docker Quickstart Deployment

### 1. Copy and Configure Environment
```bash
cp .env.template .env
nano .env
```
Provide your `BOT_TOKEN`, `ADMIN_IDS`, `SUPERGROUP_ID`, and strong passwords.

### 2. Build and Launch Containers
```bash
docker compose up -d --build
```

### 3. Verify Health & Logs
```bash
docker compose ps
docker compose logs -f app
```

### 4. Access Admin Web Panel
Open your browser and navigate to:
```text
http://localhost:8000/admin/login
or
https://yourdomain.com/admin/login
```

### 5. Setup Supergroup Topics
Add your bot as an Administrator to your supergroup, then send:
```text
/setup_topics
```
The bot will automatically generate all 6 dedicated topics with custom icons.

---

## 📁 Repository Directory Structure

```text
store-bot/
├── .env.template               # Standard production environment template
├── .env.example                # Sample environment configuration
├── docker-compose.yml          # Container orchestration (App + Redis)
├── Dockerfile                  # Official Python 3.12 container build
├── requirements.txt            # Dependencies (FastAPI, Aiogram 3, SQLAlchemy 2.0, ...)
├── main.py                     # Unified entry point (FastAPI, Bot, Scheduler)
├── app/
│   ├── config.py               # Settings validation (Pydantic Settings)
│   ├── database.py             # Asynchronous database engine & migrations
│   ├── models/                 # SQLAlchemy models (Products, Orders, Cards, Users, ...)
│   ├── services/               # Business logic core:
│   │   ├── currency.py         # Live currency engine & price formula
│   │   ├── round_robin.py      # Account rotation algorithm
│   │   ├── storefront_settings.py # Dynamic storefront customization service
│   │   ├── woocommerce.py      # 2-way WooCommerce client & sync
│   │   ├── inventory.py        # Stock tracking & alert service
│   │   ├── reporting.py        # Supergroup topic notification service
│   │   ├── backup.py           # Database backup & restore service
│   │   └── scheduler.py        # Daily cron jobs (USD update, nightly backup)
│   ├── bot/                    # Telegram bot implementation (Aiogram 3 FSM)
│   └── web/                    # FastAPI web server:
│       ├── routes/             # Admin panel, storefront, and webhook endpoints
│       ├── middlewares/        # Domain routing, auth, and security middlewares
│       └── templates/          # Jinja2 RTL templates (Admin & Storefront)
├── uploads/                    # Local storage for product images and receipts
├── data/                       # Persistent storage for SQLite DB and backup archives
└── tests/                      # Automated unit & integration tests (65 tests passed)
```

---

## 📚 Documentation & Guides

- 🏢 **[Multi-Instance Deployment Guide (MULTI_INSTANCE_GUIDE.md)](MULTI_INSTANCE_GUIDE.md)**: Deploy multiple independent store instances with separate branding, databases, bots, and domains without port conflicts.
- 🐧 **[Ubuntu Server Deployment Guide (UBUNTU_DEPLOYMENT_GUIDE.md)](UBUNTU_DEPLOYMENT_GUIDE.md)**: Complete step-by-step production deployment on clean Ubuntu 22.04 / 24.04 with Nginx & Let's Encrypt SSL.
- 📑 **[Executive Technical Proposal (PLATFORM_PROPOSAL.md)](PLATFORM_PROPOSAL.md)**: Full architecture proposal, RBAC permission matrix, and order lifecycle workflows.
- 🌐 **[WooCommerce Integration Guide (WOOCOMMERCE_INTEGRATION_GUIDE.md)](WOOCOMMERCE_INTEGRATION_GUIDE.md)**: Bi-directional WordPress sync and webhook HMAC setup.
- 📊 **[Excel Import Guide (EXCEL_IMPORT_GUIDE.md)](EXCEL_IMPORT_GUIDE.md)**: 22-column and 16-column Excel/CSV file structures.

---

## ⚖️ License & Proprietary Rights
All rights reserved by the original project author.
