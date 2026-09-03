# 🛍 Telegram Store Bot & Web Panel (Dockerized)

A production-ready, full-featured **Telegram E-Commerce Bot, Telegram Mini App (TMA), and Modern Web Administration Panel** built with Python 3.12, FastAPI, Aiogram 3, and SQLAlchemy 2.0.

[![Docker](https://img.shields.io/badge/Docker-Ready-blue.svg?logo=docker)](https://www.docker.com/)
[![Python](https://img.shields.io/badge/Python-3.12-yellow.svg?logo=python)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?logo=fastapi)](https://fastapi.tiangolo.com/)
[![Aiogram](https://img.shields.io/badge/Aiogram-3.x-2CA5E0.svg?logo=telegram)](https://docs.aiogram.dev/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## 📖 Table of Contents
1. [Key Features](#-key-features)
2. [Architecture & Tech Stack](#-architecture--tech-stack)
3. [Project Directory Structure](#-project-directory-structure)
4. [Multi-Currency & Global Profit Margin Formula](#-multi-currency--global-profit-margin-formula)
5. [Categorized Payment Gateways (Round-Robin)](#-categorized-payment-gateways)
6. [Supergroup Forum Topics Reporting](#-supergroup-forum-topics-reporting)
7. [Installation & Deployment](#-installation--deployment)
8. [Configuration (.env)](#-configuration-env)
9. [Telegram Mini App (TMA) Setup](#-telegram-mini-app-tma-setup)
10. [REST API & Admin Endpoints](#-rest-api--admin-endpoints)
11. [Running Tests](#-running-tests)
12. [Ubuntu Server Guide](#-ubuntu-server-guide)

---

## 🌟 Key Features

### 1. Telegram Bot E-Commerce Experience
- **Full Catalog Browsing**: Browse categories, view high-res product photos, descriptions, stock availability, brands, and hashtags.
- **Product Search (`/search` & Reply Button)**: Fast multi-field search across titles, brands, tags, and product descriptions.
- **Brand & Tag Filters**: Instantly filter products by brand (e.g. Apple, Samsung) or custom tags (`#gaming`, `#bestseller`).
- **Interactive Cart**: Stepper buttons (`+` / `-`), deletion, and live cart summary in chosen currency.
- **Order Tracking**: Customer order history with live status updates (Pending Payment, In Accounting Review, Packaging, Shipped).

### 2. Telegram Mini App (TMA - Single Page Application)
- **Native User Experience**: Glassmorphism UI running seamlessly inside Telegram desktop, iOS, and Android clients.
- **3-Way Real-time Currency Switcher**: Header pills `[ 🇮🇷 تومان | 🇺🇸 USD | 🇪🇺 EUR ]` dynamically recalculate product prices, cart subtotals, shipping costs, and checkout totals without page reloads.
- **Live Search Bar**: Client-side instantaneous filtering as the user types.
- **Checkout Bottom Drawer**: Customer information form, shipping method selector, international payment gateway selector, and direct receipt photo upload.
- **Telegram WebApp SDK Integration**: Native Haptic feedback on interactions, theme color matching, and dedicated `MenuButtonWebApp`.

### 3. Multi-Currency Support (Toman, USD, EUR)
- **Strict Toman Convention**: Iranian currency is calculated and formatted exclusively in **Toman (تومان)**, completely eliminating Rial ambiguity.
- **Global Profit Margin Formula**: Admin inputs base cost in USD; global profit margin (`margin_percent`) and fixed packaging fee (`fixed_fee`) are consistently preserved across USD, EUR, and Toman.
- **Automated Daily Exchange Rate Engine**: Connects to public Iranian exchange APIs (Nobitex, Wallex, Ramzinex, or custom endpoints) every morning at 09:30 to update product prices automatically.

### 4. Categorized Round-Robin Payment Gateways
Web admin manages payment accounts grouped into 4 distinct categories:
1. 🇮🇷 **Iranian Shetab Cards** (Toman): 16-digit card number with 1-tap `Click-to-Copy`, bank name, cardholder name, and IBAN (Sheba).
2. 🅿️ **PayPal** (USD / EUR): PayPal email/ID, account holder name, and payment instructions (Note / Reference).
3. 💳 **Visa Card** (USD / EUR): 16-digit international Visa number, issuing bank, cardholder name.
4. 💳 **MasterCard** (USD / EUR): 16-digit international MasterCard number, issuing bank, cardholder name.
- **Fair Load Distribution**: Automatically assigns the account with the lowest `usage_count` within the selected category.
- **Destination Account Tracking**: Both receipts and orders explicitly record and display the exact destination card or PayPal email that received the payment.

### 5. Configurable Shipping Methods
- Create and manage custom shipping options in the web panel (e.g., Express Courier 60,000 Toman, Registered Post 40,000 Toman, Free In-Person Pickup 0 Toman).
- Shipping costs convert dynamically to USD and EUR during checkout.

### 6. Telegram Supergroup Forum Topics Reporting
The bot automatically provisions 4 intelligent forum topics upon introduction to a Telegram Supergroup:
1. 🛒 **Orders & Sales Reports**: Real-time invoice alerts + automated Daily Sales Reports (at 23:55 every night) and Monthly Sales Reports.
2. 💳 **Payment Receipts & Accounting**: Displays the customer's payment slip photo, invoice total in currency, and the exact destination account details with inline buttons:
   - `[✅ Approve Receipt & Finalize Order]`
   - `[❌ Reject Receipt]`
3. 🚚 **Active Orders & Delivery**: Upon receipt approval, the packaging details, customer shipping address, phone number, and payment destination are posted here. **Any warehouse/team member** can click `[📦 Mark as Shipped]` after handing the parcel to the courier.
4. ⚠️ **Inventory & Stock Alerts**: Immediate alerts when any product falls below its low-stock threshold or runs out of stock.

### 7. Automated Nightly Database Backups
- Automatically creates a timestamped, gzip-compressed SQLite database backup every night at 23:58.
- Sends the backup file directly to the Telegram topic for disaster recovery.
- Manual backup download button available in the Web Admin settings.

### 8. Modern Glassmorphism Web Admin Panel
- **Dashboard**: Live statistics (daily/monthly revenue, orders count, pending receipts, active payment cards, live exchange rates).
- **Products Management**: Add, edit, toggle active status, adjust stock, upload product images, and categorize.
- **Orders Table**: Filter by status, inspect customer receipts in a modal, and view the exact destination payment account.
- **Payment Accounts CRUD**: 4 category tabs with round-robin usage counters.
- **Shipping Methods CRUD**: Title, cost, description, and sorting order.
- **Settings**: Live exchange rate query trigger, manual dollar rate override, profit margin %, fixed fee, supergroup ID, and backup trigger.

---

## 🏗 Architecture & Tech Stack

| Layer | Technology |
|---|---|
| **Language** | Python 3.12 (Strict typing, async/await) |
| **Bot Framework** | Aiogram 3.13+ (Long-polling & Webhooks, FSM states) |
| **Web Server** | FastAPI & Starlette (Uvicorn ASGI) |
| **Database & ORM** | SQLAlchemy 2.0 (AsyncSession), aiosqlite / asyncpg |
| **Scheduler** | APScheduler 3.10+ (AsyncIOScheduler for cron jobs) |
| **Frontend & TMA** | Vanilla JS (SPA), Vazirmatn typography, CSS Glassmorphism |
| **Containerization**| Docker & Docker Compose (Multi-stage build, healthchecks) |
| **Reverse Proxy** | Nginx + Certbot (Let's Encrypt SSL) |

---

## 📁 Project Directory Structure

```text
telegram-store-bot/
├── app/
│   ├── bot/
│   │   ├── handlers/          # Telegram Bot handlers
│   │   │   ├── start.py       # Welcome & /currency switch
│   │   │   ├── catalog.py     # Product browsing & search
│   │   │   ├── cart.py        # Shopping cart operations
│   │   │   ├── checkout.py    # Multi-currency checkout flow
│   │   │   ├── orders.py      # Customer order tracking
│   │   │   ├── admin.py       # Bot admin commands & /setup_topics
│   │   │   └── callbacks.py   # Receipt approval & shipping callbacks
│   │   ├── keyboards/         # Inline & Reply keyboards
│   │   ├── bot_instance.py    # Singleton bot & dispatcher
│   │   └── states.py          # Aiogram FSM state classes
│   ├── models/                # SQLAlchemy database models
│   │   ├── user.py            # Customer model (preferred_currency)
│   │   ├── product.py         # Category & Product models
│   │   ├── order.py           # Order, OrderItem & OrderStatus
│   │   ├── card.py            # Categorized BankCard model
│   │   ├── shipping.py        # ShippingMethod model
│   │   └── settings.py        # Key-value AppSetting model
│   ├── services/              # Core business services
│   │   ├── currency.py        # Multi-exchange rate fetcher & pricing engine
│   │   ├── round_robin.py     # Categorized payment account allocator
│   │   ├── inventory.py       # Stock validation & atomic deduction
│   │   ├── reporting.py       # Supergroup forum topics reporting
│   │   ├── scheduler.py       # Cron jobs (rates, reports, backups)
│   │   └── backup.py          # SQLite database backup generator
│   ├── web/                   # Web Administration & TMA
│   │   ├── routes/            # FastAPI API routers
│   │   │   ├── auth.py        # JWT login & session management
│   │   │   ├── dashboard.py   # Statistics & overview
│   │   │   ├── products.py    # Product CRUD
│   │   │   ├── orders.py      # Orders & receipt viewer
│   │   │   ├── cards.py       # Payment accounts management
│   │   │   ├── shipping.py    # Shipping methods management
│   │   │   ├── settings.py    # Formula & Supergroup configuration
│   │   │   └── webapp.py      # Telegram Mini App API & SPA
│   │   └── templates/         # Jinja2 HTML templates
│   │       ├── base.html      # Glassmorphism layout & sidebar
│   │       ├── dashboard.html # Analytics dashboard
│   │       ├── products.html  # Products management table
│   │       ├── orders.html    # Orders inspection & receipt modal
│   │       ├── cards.html     # Categorized accounts (4 tabs)
│   │       ├── shipping.html  # Shipping methods
│   │       ├── settings.html  # Formula & backup settings
│   │       └── webapp.html    # Telegram Mini App SPA
│   ├── config.py              # Pydantic Settings (.env validator)
│   └── database.py            # Async engine, session & init seed
├── tests/                     # Automated test suite (12 unit tests)
│   ├── test_store.py          # Pricing, inventory, round-robin tests
│   └── test_api.py            # FastAPI endpoints & TMA API tests
├── data/                      # SQLite database & automated backups
├── uploads/                   # Uploaded images (products & receipts)
├── Dockerfile                 # Production Docker image
├── docker-compose.yml         # Container definitions & volumes
├── requirements.txt           # Python dependencies
├── UBUNTU_DEPLOYMENT_GUIDE.md # Zero-to-hero Ubuntu Server deployment
├── README.md                  # Persian documentation
└── README_EN.md               # English documentation
```

---

## 💱 Multi-Currency & Global Profit Margin Formula

When an administrator creates a product in the web panel, the base cost is entered in **USD** (`base_price_usd`):

1. **For Iranian Toman (IRT)**:
   $$\text{Selling Price (IRT)} = \left(\text{Base USD} \times \text{USD Rate} \times \left(1 + \frac{\text{Margin \%}}{100}\right)\right) + \text{Fixed Fee}$$
   *(Rounded to the nearest 1,000 Tomans)*

2. **For United States Dollar (USD $)**:
   $$\text{Selling Price (USD)} = \text{Base USD} \times \left(1 + \frac{\text{Margin \%}}{100}\right) + \frac{\text{Fixed Fee}}{\text{USD Rate}} = \frac{\text{Selling Price (IRT)}}{\text{USD Rate}}$$

3. **For Euro (EUR €)**:
   $$\text{Selling Price (EUR)} = \frac{\text{Selling Price (USD)}}{\text{EUR/USD Ratio}} = \frac{\text{Selling Price (IRT)}}{\text{EUR Rate}}$$

---

## 💳 Categorized Payment Gateways

The system segregates payment accounts by `gateway_type`:
- `IRANIAN_CARD`: Shetab 16-digit card number, Iranian bank, cardholder name.
- `PAYPAL`: PayPal email/ID, account name, memo/note instructions.
- `VISA`: 16-digit international Visa number, issuing bank, cardholder.
- `MASTERCARD`: 16-digit international MasterCard number, issuing bank, cardholder.

The `get_next_payment_account(session, gateway_type)` algorithm ensures strict round-robin rotation within the chosen category:
```python
query = (
    select(BankCard)
    .where(BankCard.is_active.is_(True), BankCard.gateway_type == gateway_type)
    .order_by(BankCard.usage_count.asc(), BankCard.id.asc())
    .limit(1)
)
```

---

## 📢 Supergroup Forum Topics Reporting

When added to a Telegram Supergroup as Administrator with "Manage Topics" permission, send `/setup_topics`. The bot will automatically create:
- 🛒 **سفارشات و گزارش‌های فروش** (`TOPIC_ORDERS_ID`)
- 💳 **فیش‌های واریزی و حسابداری** (`TOPIC_RECEIPTS_ID`)
- 🚚 **سفارش‌های فعال و ارسال** (`TOPIC_ACTIVE_ORDERS_ID`)
- ⚠️ **هشدار موجودی و انبار** (`TOPIC_ALERTS_ID`)

Topic IDs are persisted in database settings and can be modified in `/admin/settings`.

---

## 🚀 Installation & Deployment

### Quick Start with Docker (Recommended)

1. **Clone the repository**:
   ```bash
   git clone https://github.com/ArianFR/telegram-store-bot.git
   cd telegram-store-bot
   ```

2. **Configure environment**:
   ```bash
   cp .env.example .env
   nano .env
   ```

3. **Run with Docker Compose**:
   ```bash
   docker compose up -d --build
   ```

4. **Access the services**:
   - Web Administration Panel: `http://localhost:8000/admin/login`
   - Telegram Mini App SPA: `http://localhost:8000/webapp`
   - Default credentials: `admin` / `adminpassword123`

---

## ⚙️ Configuration (.env)

| Variable | Default | Description |
|---|---|---|
| `BOT_TOKEN` | *Required* | Telegram Bot Token from @BotFather |
| `ADMIN_IDS` | *Required* | Comma-separated list of Telegram User IDs for admins |
| `SUPERGROUP_ID` | *Optional* | Telegram Supergroup ID (starts with `-100`) |
| `TOPIC_ORDERS_ID` | `0` | Orders & Sales report forum topic ID (0 = auto-create) |
| `TOPIC_RECEIPTS_ID` | `0` | Accounting & receipt approval topic ID (0 = auto-create) |
| `TOPIC_INVENTORY_ID`| `0` | Low stock alert forum topic ID (0 = auto-create) |
| `TOPIC_ACTIVE_ORDERS_ID`| `0` | Active orders & packaging topic ID (0 = auto-create) |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/store.db` | SQLAlchemy connection string (SQLite or PostgreSQL) |
| `WEB_HOST` | `0.0.0.0` | Bind host for FastAPI ASGI server |
| `WEB_PORT` | `8000` | Bind port for Web Panel and Mini App |
| `WEBAPP_URL` | `http://localhost:8000` | Public HTTPS domain URL for Telegram Mini App |
| `WEB_ADMIN_USERNAME` | `admin` | Admin panel login username |
| `WEB_ADMIN_PASSWORD` | `adminpassword123` | Admin panel login password |
| `SECRET_KEY` | *Change in production*| JWT encryption secret key |
| `DEFAULT_USD_RATE` | `95000.0` | Fallback USD exchange rate in Tomans |
| `DEFAULT_MARGIN_PERCENT`| `15.0` | Global store profit margin percentage (%) |
| `DEFAULT_FIXED_FEE` | `20000.0` | Fixed packaging and handling fee in Tomans |
| `DAILY_UPDATE_HOUR` | `9` | Hour for automated daily exchange rate refresh |
| `DAILY_UPDATE_MINUTE` | `30` | Minute for automated daily exchange rate refresh |

---

## 📱 Telegram Mini App (TMA) Setup

1. Open **[@BotFather](https://t.me/botfather)** in Telegram.
2. Send `/mybots` and choose your bot.
3. Go to **Bot Settings** ➔ **Menu Button** ➔ **Configure menu button**.
4. Enter the public URL: `https://yourdomain.com/webapp`.
5. Enter the button title: `🛍 Open Store` or `🛍 ورود به فروشگاه`.

---

## 🔗 REST API & Admin Endpoints

- `GET /admin/dashboard` - Analytics and metrics
- `GET /admin/products` - Product catalog management
- `POST /admin/products/add` - Create product with USD base price
- `GET /admin/orders` - Orders table with payment destination inspection
- `GET /admin/cards` - Categorized payment accounts (Filter: `?category=IRANIAN_CARD|PAYPAL|VISA|MASTERCARD`)
- `GET /admin/shipping` - Shipping methods CRUD
- `GET /admin/settings` - Exchange rate formula and backup triggers
- `GET /api/webapp/bootstrap` - Mini App initialization data (categories, products, shipping, live rates)
- `POST /api/webapp/order` - Order creation from Mini App
- `POST /api/webapp/upload-receipt` - Payment receipt image upload

---

## 🧪 Running Tests

The project includes an asynchronous test suite covering database models, multi-currency conversions, categorized round-robin allocation, stock deduction, and API endpoints:

```bash
python3 -m unittest discover -s tests
```

---

## 🐧 Ubuntu Server Guide

For a step-by-step tutorial on deploying this project from scratch on a clean Ubuntu 22.04 / 24.04 LTS server with Docker, Nginx, and free Let's Encrypt SSL, read our comprehensive guide:
👉 **[UBUNTU_DEPLOYMENT_GUIDE.md](UBUNTU_DEPLOYMENT_GUIDE.md)**

---

## 📄 License
This project is open-source and licensed under the [MIT License](LICENSE).
