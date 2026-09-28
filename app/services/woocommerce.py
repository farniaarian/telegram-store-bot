import logging
import re
import ssl
import os
import hashlib
import json
from typing import Optional, Dict, Any, Tuple
from datetime import datetime, timezone
import httpx
import aiofiles
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.setting import AppSetting
from app.models.product import Product, Category, ProductVariation, Brand
from app.models.order import Order
from app.services.currency import get_pricing_config, compute_toman_price
from app.services.seo import persian_slugify

logger = logging.getLogger("store_bot.woocommerce")


async def get_wc_config(session: Optional[AsyncSession] = None) -> Dict[str, Any]:
    """
    Retrieve WooCommerce configuration from database AppSetting with fallback to .env settings.
    """
    config = {
        "enabled": settings.WOOCOMMERCE_ENABLED,
        "url": settings.WOOCOMMERCE_URL.strip().rstrip("/"),
        "consumer_key": settings.WOOCOMMERCE_CONSUMER_KEY.strip(),
        "consumer_secret": settings.WOOCOMMERCE_CONSUMER_SECRET.strip(),
        "sync_prices_to_wc": settings.WOOCOMMERCE_SYNC_PRICES_TO_WC,
        "usd_meta_key": settings.WOOCOMMERCE_USD_META_KEY.strip() or "_usd_price",
        "webhook_secret": settings.WOOCOMMERCE_WEBHOOK_SECRET.strip(),
    }

    if session:
        keys = [
            "wc_enabled",
            "wc_url",
            "wc_consumer_key",
            "wc_consumer_secret",
            "wc_sync_prices_to_wc",
            "wc_usd_meta_key",
            "wc_webhook_secret",
        ]
        res = await session.execute(select(AppSetting).where(AppSetting.key.in_(keys)))
        settings_rows = res.scalars().all()
        row_dict = {r.key: r.value for r in settings_rows}

        if "wc_enabled" in row_dict:
            config["enabled"] = row_dict["wc_enabled"].lower() in ["true", "1", "yes"]
        if "wc_url" in row_dict and row_dict["wc_url"]:
            config["url"] = row_dict["wc_url"].strip().rstrip("/")
        if "wc_consumer_key" in row_dict and row_dict["wc_consumer_key"]:
            config["consumer_key"] = row_dict["wc_consumer_key"].strip()
        if "wc_consumer_secret" in row_dict and row_dict["wc_consumer_secret"]:
            config["consumer_secret"] = row_dict["wc_consumer_secret"].strip()
        if "wc_sync_prices_to_wc" in row_dict:
            config["sync_prices_to_wc"] = row_dict["wc_sync_prices_to_wc"].lower() in [
                "true",
                "1",
                "yes",
            ]
        if "wc_usd_meta_key" in row_dict and row_dict["wc_usd_meta_key"]:
            config["usd_meta_key"] = row_dict["wc_usd_meta_key"].strip()
        if "wc_webhook_secret" in row_dict and row_dict["wc_webhook_secret"]:
            config["webhook_secret"] = row_dict["wc_webhook_secret"].strip()

    return config


class WooCommerceClient(httpx.AsyncClient):
    """
    Specialized AsyncClient for WooCommerce REST API v3 that transparently
    routes all relative endpoint paths (with or without leading slash) to /wp-json/wc/v3/
    without relying on event hooks or brittle URL joining.
    """

    def build_request(self, method: str, url, **kwargs):
        url_str = str(url)
        if not url_str.startswith("http://") and not url_str.startswith("https://"):
            clean_endpoint = url_str.lstrip("/")
            if not clean_endpoint.startswith("wp-json/wc/v3"):
                clean_endpoint = f"wp-json/wc/v3/{clean_endpoint}"
            url = clean_endpoint
        return super().build_request(method, url, **kwargs)


def get_wc_client(
    config: Dict[str, Any], use_query_params: bool = False, verify_ssl: bool = True
) -> WooCommerceClient:
    """Create an authenticated HTTP client for WooCommerce REST API v3"""
    raw_url = config.get("url", "").strip().rstrip("/")
    # Clean any accidental /wp-json/wc/v3 or /wp-admin or /wp-json from base URL
    raw_url = re.sub(r"/wp-json(/wc/v[1-3])?/?$", "", raw_url, flags=re.IGNORECASE)
    raw_url = re.sub(r"/wp-admin/?$", "", raw_url, flags=re.IGNORECASE)

    if not raw_url.startswith("http://") and not raw_url.startswith("https://"):
        raw_url = f"https://{raw_url}"

    base_url = f"{raw_url}/"
    key = config.get("consumer_key", "").strip()
    secret = config.get("consumer_secret", "").strip()

    auth = None if use_query_params else (key, secret)
    params = (
        {"consumer_key": key, "consumer_secret": secret} if use_query_params else None
    )

    return WooCommerceClient(
        base_url=base_url,
        auth=auth,
        params=params,
        timeout=30.0,
        follow_redirects=True,
        verify=verify_ssl,
        headers={
            "User-Agent": "TelegramStoreBot-WooCommerceSync/2.0",
            "Accept": "application/json",
        },
    )


async def test_wc_connection(
    url: Optional[str] = None,
    key: Optional[str] = None,
    secret: Optional[str] = None,
    session: Optional[AsyncSession] = None,
) -> Tuple[bool, str, Dict[str, Any]]:
    """
    Test connectivity to the WooCommerce REST API.
    Returns (success, message, info_dict).
    """
    conf = await get_wc_config(session)
    wc_url = (url or conf.get("url", "")).strip().rstrip("/")
    wc_key = (key or conf.get("consumer_key", "")).strip()
    wc_secret = (secret or conf.get("consumer_secret", "")).strip()

    if not wc_url or not wc_key or not wc_secret:
        return (
            False,
            "آدرس سایت و کلیدهای ووکامرس (Consumer Key / Secret) در تنظیمات تکمیل نشده‌اند.",
            {},
        )

    # Normalize URL: strip trailing paths, ensure https
    wc_url = re.sub(r"/wp-json(/wc/v[1-3])?/?$", "", wc_url, flags=re.IGNORECASE)
    wc_url = re.sub(r"/wp-admin/?$", "", wc_url, flags=re.IGNORECASE)
    if not wc_url.startswith("http://") and not wc_url.startswith("https://"):
        wc_url = f"https://{wc_url}"

    test_config = {"url": wc_url, "consumer_key": wc_key, "consumer_secret": wc_secret}

    last_error_message = None
    last_response = None

    # Test strategy:
    # 1. Basic Auth with SSL verification (Standard)
    # 2. Basic Auth with SSL bypass (if host certificate chain is incomplete)
    # 3. Query Params Auth with SSL verification (for hosts that strip Authorization header)
    # 4. Query Params Auth with SSL bypass
    attempts = [
        {"use_qp": False, "verify_ssl": True, "label": "Basic Auth"},
        {"use_qp": False, "verify_ssl": False, "label": "Basic Auth (SSL Bypass)"},
        {"use_qp": True, "verify_ssl": True, "label": "Query Params"},
        {"use_qp": True, "verify_ssl": False, "label": "Query Params (SSL Bypass)"},
    ]

    for attempt in attempts:
        try:
            async with get_wc_client(
                test_config,
                use_query_params=attempt["use_qp"],
                verify_ssl=attempt["verify_ssl"],
            ) as client:
                # 1. Try system_status endpoint first (provides detailed version info)
                resp = await client.get("/system_status")
                if resp.status_code == 200:
                    try:
                        data = resp.json()
                        env = data.get("environment", {})
                        info = {
                            "site_title": env.get("site_title", "فروشگاه وردپرس"),
                            "home_url": env.get("home_url", wc_url),
                            "wc_version": env.get("version", "N/A"),
                            "wp_version": env.get("wp_version", "N/A"),
                        }
                    except Exception:
                        info = {"site_url": wc_url}

                    note = ""
                    if attempt["use_qp"]:
                        note += " (از طریق پارامترهای امن URL)"
                    if not attempt["verify_ssl"]:
                        note += " [با نادیده گرفتن گواهی موقت SSL]"

                    wc_ver_str = (
                        f" (نسخه ووکامرس: {info.get('wc_version')})"
                        if info.get("wc_version")
                        else ""
                    )
                    return (
                        True,
                        f"اتصال به ووکامرس با موفقیت برقرار شد{wc_ver_str}{note}.",
                        info,
                    )

                # 2. Fallback to /products endpoint (in case key only has read products permission)
                prod_resp = await client.get("/products", params={"per_page": 1})
                if prod_resp.status_code == 200:
                    note = ""
                    if attempt["use_qp"]:
                        note += " (از طریق پارامترهای امن URL)"
                    if not attempt["verify_ssl"]:
                        note += " [با نادیده گرفتن گواهی موقت SSL]"
                    return (
                        True,
                        f"اتصال به ووکامرس برقرار شد و محصولات در دسترس هستند{note}.",
                        {"site_url": wc_url},
                    )

                last_response = prod_resp if prod_resp.status_code != 404 else resp

                # If 401 or 403 on Basic Auth, continue to query params attempt
                if (
                    resp.status_code in (401, 403)
                    or prod_resp.status_code in (401, 403)
                ) and not attempt["use_qp"]:
                    continue

        except (httpx.ConnectTimeout, httpx.ReadTimeout, httpx.TimeoutException):
            last_error_message = "خطای وقفه زمانی (Timeout): سرور وردپرس در زمان مقرر (۳۰ ثانیه) پاسخ نداد. لطفاً دسترسی به سرور و فایروال یا افزونه‌های امنیتی هاست را بررسی کنید."
        except (httpx.ConnectError, ssl.SSLError) as e:
            err_str = str(e).strip()
            if "SSL" in err_str or "CERTIFICATE" in err_str:
                # Continue loop to try SSL bypass
                last_error_message = (
                    f"خطای تأیید گواهی SSL: {err_str or 'گواهی امنیتی معتبر نیست'}"
                )
                continue
            else:
                last_error_message = f"عدم امکان اتصال به سرور وردپرس ({err_str or 'آدرس در دسترس نیست'}). لطفاً بررسی کنید هاست شما فعال بوده و دامنه بدون فیلتر پاسخ دهد."
        except Exception as e:
            err_detail = str(e).strip() or type(e).__name__
            last_error_message = f"خطا در برقراری ارتباط: {err_detail}"

    # If we got a response from the server with error status code (e.g. 401, 403, 404, 500)
    if last_response is not None:
        err_msg = ""
        try:
            err_json = last_response.json()
            if isinstance(err_json, dict) and "message" in err_json:
                err_msg = f": {err_json['message']}"
        except Exception:
            pass

        if last_response.status_code in [401, 403]:
            return (
                False,
                f"خطای اعتبارسنجی ({last_response.status_code}): کلیدهای Consumer Key یا Consumer Secret نامعتبر هستند یا دسترسی Read ندارند{err_msg}.",
                {},
            )
        elif last_response.status_code == 404:
            return (
                False,
                f"خطای ۴۰۴: مسیر REST API در سایت یافت نشد{err_msg}. لطفاً در پیشخوان وردپرس > تنظیمات > پیوندهای یکتا، ساختار را روی «نام نوشته» (Post name) ذخیره کنید.",
                {},
            )
        elif last_response.status_code == 500:
            return (
                False,
                f"خطای ۵۰۰ سرور وردپرس{err_msg}. یکی از افزونه‌های وردپرس مانع پاسخگویی REST API شده است.",
                {},
            )
        else:
            return (
                False,
                f"پاسخ ناموفق از سرور وردپرس: کد وضعیت {last_response.status_code}{err_msg}",
                {},
            )

    return (
        False,
        last_error_message
        or "خطا در برقراری ارتباط با سرور ووکامرس. لطفاً آدرس سایت و کلیدها را بررسی کنید.",
        {},
    )


def clean_wc_html(text: Optional[str], max_length: int = 3000) -> str:
    """Clean HTML tags and unescape HTML entities from WooCommerce text"""
    if not text:
        return ""
    import html as py_html

    clean = re.sub(r"<[^>]+>", " ", text)
    clean = " ".join(clean.split())
    return py_html.unescape(clean).strip()[:max_length]


async def download_wc_image(image_url: Optional[str], wc_id: int) -> Optional[str]:
    """
    Downloads product image from WooCommerce / WordPress media URL and saves it locally
    into settings.UPLOAD_DIR / 'products'.
    Returns '/uploads/products/{filename}' so that no separate manual upload is required.
    If download fails or image_url is invalid, returns the original remote URL as fallback.
    """
    if not image_url or not isinstance(image_url, str):
        return None
    image_url = image_url.strip()
    if not image_url:
        return None
    if not (image_url.startswith("http://") or image_url.startswith("https://")):
        return image_url

    try:
        clean_url = image_url.split("?")[0]
        ext = os.path.splitext(clean_url)[1].lower()
        if not ext or ext not in [".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"]:
            ext = ".jpg"

        url_hash = hashlib.md5(image_url.encode("utf-8")).hexdigest()[:10]
        filename = f"wc_{wc_id}_{url_hash}{ext}"
        save_dir = settings.UPLOAD_DIR / "products"
        save_dir.mkdir(parents=True, exist_ok=True)
        local_file = save_dir / filename

        # If already downloaded and valid, return local web path
        if local_file.exists() and local_file.stat().st_size > 0:
            return f"/uploads/products/{filename}"

        # Download image bytes
        async with httpx.AsyncClient(
            timeout=15.0, follow_redirects=True, verify=False
        ) as client:
            resp = await client.get(image_url)
            if resp.status_code == 200 and len(resp.content) > 0:
                async with aiofiles.open(local_file, "wb") as f:
                    await f.write(resp.content)
                logger.info(
                    f"Successfully downloaded WC image for product #{wc_id}: {filename}"
                )
                return f"/uploads/products/{filename}"
            else:
                logger.warning(
                    f"Failed to download WC image for #{wc_id}, status: {resp.status_code}"
                )
                return image_url
    except Exception as e:
        logger.warning(f"Error downloading WC image ({image_url}) for #{wc_id}: {e}")
        return image_url


def extract_brand_from_wc_data(p_data: dict) -> Optional[str]:
    """
    Extracts brand name from WooCommerce product payload.
    Supports:
    1. 'brands' taxonomy list (e.g. from WooCommerce Brands plugins)
    2. 'attributes' with names matching brand / برند / سازنده / pa_brand
    3. 'meta_data' with keys like _brand, brand, _product_brand
    """
    # 1. Direct brands list
    wc_brands = p_data.get("brands", [])
    if isinstance(wc_brands, list) and wc_brands:
        first_b = wc_brands[0]
        if isinstance(first_b, dict) and first_b.get("name"):
            return str(first_b["name"]).strip()
        elif isinstance(first_b, str) and first_b.strip():
            return first_b.strip()

    # 2. Attributes
    attributes = p_data.get("attributes", [])
    if isinstance(attributes, list):
        for attr in attributes:
            if not isinstance(attr, dict):
                continue
            attr_name = (attr.get("name") or "").lower().strip()
            attr_slug = (attr.get("slug") or "").lower().strip()
            if any(
                k in attr_name or k in attr_slug
                for k in ["brand", "برند", "سازنده", "pa_brand"]
            ):
                options = attr.get("options", [])
                if options and len(options) > 0:
                    return str(options[0]).strip()

    # 3. Meta data
    meta_data = p_data.get("meta_data", [])
    if isinstance(meta_data, list):
        for m in meta_data:
            if not isinstance(m, dict):
                continue
            m_key = (m.get("key") or "").lower().strip()
            if m_key in ["_brand", "brand", "_product_brand", "wc_brand", "pa_brand"]:
                val = m.get("value")
                if val and isinstance(val, str) and val.strip():
                    return val.strip()

    return None


async def ensure_brand_in_db(
    session: AsyncSession, brand_name: Optional[str]
) -> Optional[str]:
    """
    Ensures the brand exists in the Brand table so it appears in the taxonomy manager and filters.
    """
    if not brand_name:
        return None
    clean_brand = brand_name.strip()
    if not clean_brand:
        return None

    res = await session.execute(select(Brand).where(Brand.name == clean_brand))
    b = res.scalar_one_or_none()
    if not b:
        slug = (
            persian_slugify(clean_brand) or f"brand-{int(datetime.now().timestamp())}"
        )
        # Ensure slug uniqueness
        slug_check = await session.execute(select(Brand).where(Brand.slug == slug))
        if slug_check.scalar_one_or_none():
            slug = f"{slug}-{int(datetime.now().timestamp()) % 10000}"

        b = Brand(
            name=clean_brand,
            slug=slug,
            is_active=True,
        )
        session.add(b)
        await session.flush()
    else:
        b.is_active = True

    return clean_brand


async def ensure_wc_category(
    session: AsyncSession, wc_cat_data: dict, category_map: Dict[int, Category]
) -> Optional[Category]:
    """
    Ensures a WooCommerce category exists in the local database.
    Updates name/description if changed in WordPress.
    """
    if not wc_cat_data or not isinstance(wc_cat_data, dict):
        return None
    wc_cat_id = wc_cat_data.get("id")
    cat_name = (wc_cat_data.get("name") or "").strip()
    if not cat_name:
        return None

    if wc_cat_id and wc_cat_id in category_map:
        return category_map[wc_cat_id]

    res = await session.execute(select(Category).where(Category.name == cat_name))
    local_cat = res.scalar_one_or_none()
    cat_desc = wc_cat_data.get("description") or None

    if not local_cat:
        local_cat = Category(
            name=cat_name,
            description=cat_desc,
            is_active=True,
        )
        session.add(local_cat)
        await session.flush()
    else:
        if cat_desc and not local_cat.description:
            local_cat.description = cat_desc
        local_cat.is_active = True

    if wc_cat_id:
        category_map[wc_cat_id] = local_cat
    return local_cat


async def sync_products_from_wc(session: AsyncSession) -> Dict[str, Any]:
    """
    Sync categories, brands, products, images, and variations from WooCommerce into local database.
    Calculates selling price using the live exchange rate and profit formula.
    """
    conf = await get_wc_config(session)
    if not conf["enabled"]:
        return {"success": False, "message": "یکپارچه‌سازی ووکامرس غیرفعال است."}

    if not conf["url"] or not conf["consumer_key"] or not conf["consumer_secret"]:
        return {
            "success": False,
            "message": "اطلاعات اتصال به ووکامرس در تنظیمات تکمیل نشده است.",
        }

    rate, margin, fee = await get_pricing_config(session)
    created_count = 0
    updated_count = 0
    images_downloaded_count = 0
    no_image_in_wc_count = 0

    try:
        async with get_wc_client(conf) as client:
            # 1. Sync Categories across all pages
            category_map: Dict[int, Category] = {}
            cat_page = 1
            while cat_page <= 10:
                cat_resp = await client.get(
                    "/products/categories", params={"per_page": 100, "page": cat_page}
                )
                if cat_resp.status_code != 200:
                    break
                wc_categories = cat_resp.json()
                if not wc_categories or not isinstance(wc_categories, list):
                    break
                for wc_cat in wc_categories:
                    await ensure_wc_category(session, wc_cat, category_map)
                if len(wc_categories) < 100:
                    break
                cat_page += 1
            await session.commit()

            # 2. Sync Brands if WooCommerce Brands API exists
            try:
                b_resp = await client.get("/products/brands", params={"per_page": 100})
                if b_resp.status_code != 200:
                    b_resp = await client.get("/brands", params={"per_page": 100})
                if b_resp.status_code == 200:
                    wc_brands = b_resp.json()
                    if isinstance(wc_brands, list):
                        for b_data in wc_brands:
                            b_name = b_data.get("name")
                            if b_name:
                                await ensure_brand_in_db(session, b_name)
                        await session.commit()
            except Exception as b_err:
                logger.debug(
                    f"WooCommerce Brands direct endpoint not available: {b_err}"
                )

            # 3. Sync Products
            page = 1
            all_wc_products = []
            while page <= 10:  # Up to 1000 products per sync loop
                prod_resp = await client.get(
                    "/products",
                    params={"per_page": 100, "page": page, "status": "publish"},
                )
                if prod_resp.status_code != 200:
                    break
                batch = prod_resp.json()
                if not batch or not isinstance(batch, list):
                    break
                all_wc_products.extend(batch)
                if len(batch) < 100:
                    break
                page += 1

            if len(all_wc_products) == 0:
                logger.info(
                    "WooCommerce store is empty (0 products found). "
                    "Auto-populating WooCommerce with all local products and images..."
                )
                push_res = await push_all_products_to_wc(
                    session, force_images=True, client=client
                )
                return {
                    "success": True,
                    "created": 0,
                    "updated": 0,
                    "pushed": push_res.get("pushed", 0),
                    "message": (
                        f"فروشگاه وردپرس خالی بود (هیچ کالایی یافت نشد). "
                        f"تعداد {push_res.get('pushed', 0)} محصول همراه با تصاویر، دسته‌بندی و تنوع‌ها به صورت خودکار به ووکامرس ارسال و متصل شدند."
                    ),
                }

            for p_data in all_wc_products:
                wc_id = p_data.get("id")
                title = p_data.get("name", "").strip()
                if not title or not wc_id:
                    continue

                sku = p_data.get("sku") or ""
                description = (
                    p_data.get("short_description") or p_data.get("description") or ""
                )
                clean_desc = clean_wc_html(description)

                # Images: download and store locally
                images = p_data.get("images", [])
                raw_image_url = None
                if images and isinstance(images, list):
                    for img_item in images:
                        cand = (
                            img_item.get("src")
                            if isinstance(img_item, dict)
                            else str(img_item)
                        )
                        if cand and "placeholder" not in str(cand).lower():
                            raw_image_url = str(cand).strip()
                            break

                image_url = None
                if raw_image_url:
                    image_url = await download_wc_image(raw_image_url, wc_id)
                    if image_url:
                        images_downloaded_count += 1
                    else:
                        no_image_in_wc_count += 1
                else:
                    no_image_in_wc_count += 1

                # Stock
                manage_stock = p_data.get("manage_stock", False)
                stock_status = p_data.get("stock_status", "instock")
                if manage_stock:
                    stock_qty = p_data.get("stock_quantity") or 0
                else:
                    stock_qty = 50 if stock_status == "instock" else 0

                # Brand extraction and registration in Brand table
                brand = extract_brand_from_wc_data(p_data)
                if brand:
                    await ensure_brand_in_db(session, brand)

                # Tags extraction
                wc_tags = p_data.get("tags", [])
                tag_names = [
                    t.get("name")
                    for t in wc_tags
                    if isinstance(t, dict) and t.get("name")
                ]
                tags_str = ", ".join(tag_names) if tag_names else None

                # Extract USD base price from meta or regular price
                usd_price = None
                meta_data = p_data.get("meta_data", [])
                meta_key = conf.get("usd_meta_key", "_usd_price")

                for m in meta_data:
                    if isinstance(m, dict) and m.get("key") in [
                        meta_key,
                        "_usd_price",
                        "base_price_usd",
                        "usd_price",
                    ]:
                        try:
                            val = float(str(m.get("value")).replace(",", "").strip())
                            if val > 0:
                                usd_price = val
                                break
                        except (ValueError, TypeError):
                            pass

                # Fallback: check regular price
                reg_price_str = p_data.get("regular_price") or p_data.get("price") or ""
                try:
                    reg_num = float(str(reg_price_str).strip())
                except (ValueError, TypeError):
                    reg_num = 0.0

                if usd_price is None:
                    if 0 < reg_num <= 500:
                        usd_price = reg_num
                    else:
                        usd_price = (
                            round(reg_num / rate, 2)
                            if (reg_num > 0 and rate > 0)
                            else 10.0
                        )

                # Calculate selling price in Tomans using formula
                current_price = compute_toman_price(usd_price, rate, margin, fee)

                # Match or create Category
                cat_id = None
                wc_cats = p_data.get("categories", [])
                if wc_cats and isinstance(wc_cats, list):
                    first_cat = wc_cats[0]
                    local_c = await ensure_wc_category(session, first_cat, category_map)
                    if local_c:
                        cat_id = local_c.id

                # Upsert into Product table
                existing_res = await session.execute(
                    select(Product).where(Product.wc_product_id == wc_id)
                )
                prod = existing_res.scalar_one_or_none()

                if not prod:
                    prod = Product(
                        wc_product_id=wc_id,
                        wc_sku=sku,
                        title=title,
                        brand=brand,
                        tags=tags_str,
                        description=clean_desc,
                        base_price_usd=usd_price,
                        current_price_irr=current_price,
                        stock_quantity=max(0, stock_qty),
                        image_url=image_url,
                        category_id=cat_id,
                        is_active=(stock_status != "outofstock"),
                        wc_sync_at=datetime.now(timezone.utc).replace(tzinfo=None),
                    )
                    session.add(prod)
                    created_count += 1
                else:
                    prod.title = title
                    prod.wc_sku = sku
                    if brand:
                        prod.brand = brand
                    if tags_str:
                        prod.tags = tags_str
                    if clean_desc:
                        prod.description = clean_desc
                    prod.base_price_usd = usd_price
                    prod.current_price_irr = current_price
                    prod.stock_quantity = max(0, stock_qty)
                    if image_url:
                        prod.image_url = image_url
                    if cat_id:
                        prod.category_id = cat_id
                    prod.is_active = stock_status != "outofstock"
                    prod.wc_sync_at = datetime.now(timezone.utc).replace(tzinfo=None)
                    updated_count += 1

                # Check for variable product type
                is_variable = p_data.get("type") == "variable"
                if is_variable:
                    prod.product_type = "variable"
                    await session.flush()
                    try:
                        var_resp = await client.get(
                            f"/products/{wc_id}/variations", params={"per_page": 100}
                        )
                        if var_resp.status_code == 200:
                            for v_data in var_resp.json():
                                var_id = v_data.get("id")
                                var_attrs = v_data.get("attributes", [])
                                var_title_parts = [
                                    f"{a.get('option', '')}"
                                    for a in var_attrs
                                    if a.get("option")
                                ]
                                var_title = (
                                    " - ".join(var_title_parts) or f"تنوع #{var_id}"
                                )

                                var_usd = None
                                for m in v_data.get("meta_data", []):
                                    if m.get("key") in [
                                        meta_key,
                                        "_usd_price",
                                        "base_price_usd",
                                        "usd_price",
                                    ]:
                                        try:
                                            val = float(
                                                str(m.get("value"))
                                                .replace(",", "")
                                                .strip()
                                            )
                                            if val > 0:
                                                var_usd = val
                                                break
                                        except (ValueError, TypeError):
                                            pass
                                if var_usd is None:
                                    v_reg_str = (
                                        v_data.get("regular_price")
                                        or v_data.get("price")
                                        or ""
                                    )
                                    try:
                                        v_reg_num = float(str(v_reg_str).strip())
                                        var_usd = (
                                            v_reg_num
                                            if (0 < v_reg_num <= 500)
                                            else (
                                                round(v_reg_num / rate, 2)
                                                if (v_reg_num > 0 and rate > 0)
                                                else 10.0
                                            )
                                        )
                                    except (ValueError, TypeError):
                                        var_usd = 10.0

                                var_price = compute_toman_price(
                                    var_usd, rate, margin, fee
                                )
                                var_stock = v_data.get("stock_quantity") or (
                                    15 if v_data.get("stock_status") == "instock" else 0
                                )

                                existing_var_res = await session.execute(
                                    select(ProductVariation).where(
                                        ProductVariation.wc_variation_id == var_id
                                    )
                                )
                                var_obj = existing_var_res.scalar_one_or_none()
                                if not var_obj:
                                    var_obj = ProductVariation(
                                        product_id=prod.id,
                                        wc_variation_id=var_id,
                                        title=var_title,
                                        sku=v_data.get("sku") or "",
                                        base_price_usd=var_usd,
                                        current_price_irr=var_price,
                                        stock_quantity=max(0, var_stock),
                                        is_active=(
                                            v_data.get("stock_status") != "outofstock"
                                        ),
                                    )
                                    session.add(var_obj)
                                else:
                                    var_obj.product_id = prod.id
                                    var_obj.title = var_title
                                    var_obj.base_price_usd = var_usd
                                    var_obj.current_price_irr = var_price
                                    var_obj.stock_quantity = max(0, var_stock)
                                    var_obj.is_active = (
                                        v_data.get("stock_status") != "outofstock"
                                    )
                    except Exception as err:
                        logger.warning(
                            f"Could not fetch variations for WC product #{wc_id}: {err}"
                        )

            await session.commit()

            # Push calculated prices back to WooCommerce if configured
            if conf.get("sync_prices_to_wc", True):
                await push_prices_to_wc(session)

            total_synced = created_count + updated_count
            logger.info(
                f"WooCommerce Sync complete: {created_count} created, {updated_count} updated. "
                f"Images downloaded: {images_downloaded_count}, Without image in WC: {no_image_in_wc_count}."
            )
            msg = (
                f"همگام‌سازی کامل شد: {total_synced} کالا بررسی شدند "
                f"({images_downloaded_count} تصویر دانلود و ذخیره شد"
            )
            if no_image_in_wc_count > 0:
                msg += (
                    f"، {no_image_in_wc_count} کالا در وردپرس فاقد تصویر شاخص بودند)."
                )
            else:
                msg += ")."

            return {
                "success": True,
                "created": created_count,
                "updated": updated_count,
                "total": total_synced,
                "images_downloaded": images_downloaded_count,
                "no_image_count": no_image_in_wc_count,
                "message": msg,
            }

    except Exception as e:
        logger.error(f"Error during WooCommerce sync: {e}", exc_info=True)
        return {"success": False, "message": f"خطا در همگام‌سازی با ووکامرس: {str(e)}"}


async def push_prices_to_wc(session: AsyncSession) -> int:
    """
    Pushes calculated selling prices in Tomans to WooCommerce products.
    """
    conf = await get_wc_config(session)
    if not conf["enabled"] or not conf["url"]:
        return 0

    res = await session.execute(
        select(Product).where(
            Product.wc_product_id.isnot(None), Product.current_price_irr > 0
        )
    )
    products = res.scalars().all()
    if not products:
        return 0

    updated_count = 0
    try:
        async with get_wc_client(conf) as client:
            # Process in chunks of 50 products per batch
            chunk_size = 50
            for i in range(0, len(products), chunk_size):
                chunk = products[i : i + chunk_size]
                batch_payload = {
                    "update": [
                        {
                            "id": p.wc_product_id,
                            "regular_price": str(p.current_price_irr),
                        }
                        for p in chunk
                    ]
                }
                resp = await client.post("/products/batch", json=batch_payload)
                if resp.status_code == 200:
                    data = resp.json()
                    updated_count += len(data.get("update", []))
                    logger.info(
                        f"Updated {len(chunk)} product prices in WooCommerce batch."
                    )
                else:
                    logger.warning(
                        f"Batch price update returned status {resp.status_code}: {resp.text}"
                    )

            # Also batch update variations
            var_res = await session.execute(
                select(ProductVariation)
                .join(ProductVariation.product)
                .where(
                    ProductVariation.wc_variation_id.isnot(None),
                    Product.wc_product_id.isnot(None),
                    ProductVariation.current_price_irr > 0,
                )
            )
            variations = var_res.scalars().all()
            vars_by_parent = {}
            for v in variations:
                parent_wc_id = v.product.wc_product_id
                vars_by_parent.setdefault(parent_wc_id, []).append(v)

            for parent_wc_id, v_list in vars_by_parent.items():
                v_batch = {
                    "update": [
                        {
                            "id": v.wc_variation_id,
                            "regular_price": str(v.current_price_irr),
                        }
                        for v in v_list
                    ]
                }
                v_resp = await client.post(
                    f"/products/{parent_wc_id}/variations/batch", json=v_batch
                )
                if v_resp.status_code in [200, 201]:
                    v_data = v_resp.json()
                    updated_count += len(v_data.get("update", []))

        return updated_count
    except Exception as e:
        logger.error(f"Failed to push prices to WooCommerce: {e}")
        return updated_count


async def update_wc_stock(
    wc_product_id: int, new_quantity: int, session: Optional[AsyncSession] = None
) -> bool:
    """
    Update stock of a single product directly in WooCommerce.
    """
    conf = await get_wc_config(session)
    if not conf["enabled"] or not conf["url"] or not wc_product_id:
        return False

    try:
        async with get_wc_client(conf) as client:
            resp = await client.put(
                f"/products/{wc_product_id}",
                json={"manage_stock": True, "stock_quantity": max(0, new_quantity)},
            )
            return resp.status_code == 200
    except Exception as e:
        logger.error(f"Failed to update stock for WC product #{wc_product_id}: {e}")
        return False


async def resolve_product_image_url(
    product: Product, session: AsyncSession
) -> Optional[str]:
    """
    Resolves product.image_url to a publicly accessible absolute HTTP/HTTPS URL
    for WooCommerce REST API to fetch and set as featured image.
    """
    if not product.image_url:
        return None

    raw_img = str(product.image_url).strip()
    if raw_img.startswith("http://") or raw_img.startswith("https://"):
        return raw_img

    filename = os.path.basename(raw_img)
    if not filename or filename == "default-product.png":
        return None

    res = await session.execute(
        select(AppSetting).where(
            AppSetting.key.in_(["storefront_url", "webapp_url", "wc_public_url"])
        )
    )
    rows = {r.key: r.value for r in res.scalars().all()}

    base_url = (
        (
            rows.get("storefront_url")
            or rows.get("webapp_url")
            or settings.STOREFRONT_URL
            or settings.WEBAPP_URL
            or (
                f"https://{settings.STOREFRONT_DOMAIN}"
                if settings.STOREFRONT_DOMAIN
                else ""
            )
            or "http://localhost:8000"
        )
        .strip()
        .rstrip("/")
    )

    return f"{base_url}/uploads/products/{filename}"


async def ensure_wc_category_for_push(
    client: WooCommerceClient,
    category_name: str,
    cat_cache: Optional[Dict[str, int]] = None,
) -> Optional[int]:
    """
    Ensure category exists on WooCommerce. Returns wc_category_id.
    Uses cat_cache to avoid duplicate API requests.
    """
    if not category_name or not category_name.strip():
        return None
    name = category_name.strip()
    if cat_cache is not None and name in cat_cache:
        return cat_cache[name]

    try:
        resp = await client.get(
            "/products/categories", params={"search": name, "per_page": 10}
        )
        if resp.status_code == 200:
            c_data = resp.json()
            if isinstance(c_data, list):
                for c in c_data:
                    if (
                        isinstance(c, dict)
                        and c.get("name", "").strip().lower() == name.lower()
                    ):
                        cat_id = c.get("id")
                        if cat_cache is not None:
                            cat_cache[name] = cat_id
                        return cat_id

        create_resp = await client.post("/products/categories", json={"name": name})
        if create_resp.status_code in [200, 201]:
            cr_data = create_resp.json()
            if isinstance(cr_data, dict):
                cat_id = cr_data.get("id")
                if cat_cache is not None:
                    cat_cache[name] = cat_id
                return cat_id
    except Exception as e:
        logger.warning(f"Failed to ensure WC category '{name}': {e}")

    return None


async def push_product_to_wc(
    session: AsyncSession,
    product: Product,
    force_images: bool = False,
    client: Optional[WooCommerceClient] = None,
    cat_cache: Optional[Dict[str, int]] = None,
    commit: bool = True,
) -> Optional[int]:
    """
    Bi-directional: Pushes a product created or edited in Bot / Admin Panel to WooCommerce.
    Creates product if product.wc_product_id is None, otherwise updates existing.
    Handles images, categories, tags, brands, and bridges local variations to WC variable attributes.
    Returns wc_product_id.
    """
    conf = await get_wc_config(session)
    if not conf["enabled"] or not conf["url"]:
        return None

    usd_meta_key = conf.get("usd_meta_key") or "_usd_price"
    payload: Dict[str, Any] = {
        "name": product.title,
        "description": product.description or "",
        "regular_price": str(product.current_price_irr or 0),
        "manage_stock": True,
        "stock_quantity": max(0, product.stock_quantity or 0),
        "status": "publish" if product.is_active else "draft",
        "meta_data": [
            {"key": usd_meta_key, "value": str(product.base_price_usd or 0.0)}
        ],
    }

    if product.wc_sku:
        payload["sku"] = product.wc_sku

    if product.wholesale_price_irr:
        payload["meta_data"].append(
            {"key": "_wholesale_price", "value": str(product.wholesale_price_irr)}
        )
    if product.wholesale_price_usd:
        payload["meta_data"].append(
            {"key": "_wholesale_price_usd", "value": str(product.wholesale_price_usd)}
        )
    if product.custom_margin_percent is not None:
        payload["meta_data"].append(
            {
                "key": "_custom_margin_percent",
                "value": str(product.custom_margin_percent),
            }
        )

    if product.tags:
        tag_items = [{"name": t.strip()} for t in product.tags.split(",") if t.strip()]
        if tag_items:
            payload["tags"] = tag_items

    if product.brand:
        payload["attributes"] = [
            {
                "name": "برند",
                "visible": True,
                "variation": False,
                "options": [product.brand],
            }
        ]

    # Resolve image URL if needed
    img_url = await resolve_product_image_url(product, session)
    if img_url:
        if not product.wc_product_id or force_images:
            payload["images"] = [{"src": img_url}]

    # Load variations if variable
    variations = []
    has_structured = False
    attr_keys: list[str] = []
    if product.is_variable:
        var_res = await session.execute(
            select(ProductVariation).where(ProductVariation.product_id == product.id)
        )
        variations = var_res.scalars().all()
        if variations:
            payload["type"] = "variable"

            # Check if any variation has structured JSON attributes
            for v in variations:
                if v.attributes_json:
                    try:
                        d = json.loads(v.attributes_json)
                        if isinstance(d, dict) and d:
                            has_structured = True
                            for k in d.keys():
                                if k and k not in attr_keys:
                                    attr_keys.append(k)
                    except Exception:
                        pass

            if has_structured and attr_keys:
                for k in attr_keys:
                    opts = []
                    for v in variations:
                        if v.attributes_json:
                            try:
                                d = json.loads(v.attributes_json)
                                val = str(d.get(k, "")).strip()
                                if val and val not in opts:
                                    opts.append(val)
                            except Exception:
                                pass
                    if opts:
                        payload.setdefault("attributes", []).append(
                            {
                                "name": k,
                                "visible": True,
                                "variation": True,
                                "options": opts,
                            }
                        )
            else:
                var_options = list(
                    dict.fromkeys(
                        [
                            v.title.strip()
                            for v in variations
                            if v.title and v.title.strip()
                        ]
                    )
                )
                if var_options:
                    payload.setdefault("attributes", []).append(
                        {
                            "name": "مشخصات",
                            "visible": True,
                            "variation": True,
                            "options": var_options,
                        }
                    )
        else:
            payload["type"] = "simple"
    else:
        payload["type"] = "simple"

    # Category matching
    cat_name = None
    if product.category_id:
        if hasattr(product, "category") and product.category:
            cat_name = product.category.name
        else:
            c_res = await session.execute(
                select(Category).where(Category.id == product.category_id)
            )
            c_obj = c_res.scalar_one_or_none()
            if c_obj:
                cat_name = c_obj.name

    async def _do_push(cl: WooCommerceClient) -> Optional[int]:
        nonlocal cat_name

        async def _save():
            if commit:
                await session.commit()
            else:
                await session.flush()

        if cat_name:
            wc_cat_id = await ensure_wc_category_for_push(cl, cat_name, cat_cache)
            if wc_cat_id:
                payload["categories"] = [{"id": wc_cat_id}]

        wc_id = product.wc_product_id
        if wc_id:
            resp = await cl.put(f"/products/{wc_id}", json=payload)
            if resp.status_code == 200:
                product.wc_sync_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await _save()
                logger.info(
                    f"Updated product #{product.id} on WooCommerce (WC ID: {wc_id})"
                )
            elif resp.status_code == 404:
                wc_id = None
                product.wc_product_id = None

        if not wc_id:
            resp = await cl.post("/products", json=payload)
            if resp.status_code in [200, 201]:
                data = resp.json()
                wc_id = data.get("id")
                product.wc_product_id = wc_id
                product.wc_sync_at = datetime.now(timezone.utc).replace(tzinfo=None)
                await _save()
                logger.info(
                    f"Created product #{product.id} on WooCommerce with WC ID #{wc_id}"
                )
            elif resp.status_code == 400 and product.wc_sku:
                err_text = resp.text
                if "product_invalid_sku" in err_text:
                    find_resp = await cl.get(
                        "/products", params={"sku": product.wc_sku}
                    )
                    if find_resp.status_code == 200 and find_resp.json():
                        existing_p = find_resp.json()[0]
                        wc_id = existing_p.get("id")
                        product.wc_product_id = wc_id
                        put_resp = await cl.put(f"/products/{wc_id}", json=payload)
                        if put_resp.status_code == 200:
                            product.wc_sync_at = datetime.now(timezone.utc).replace(
                                tzinfo=None
                            )
                            await _save()
                            logger.info(
                                f"Relinked existing WC product #{wc_id} with SKU {product.wc_sku}"
                            )
            else:
                logger.warning(
                    f"Failed to push product to WooCommerce: {resp.status_code} - {resp.text}"
                )
                return None

        # Push child variations if variable
        if product.is_variable and variations and wc_id:
            var_create = []
            var_update = []
            for v in variations:
                v_title = (v.title or "").strip()
                v_attrs = []
                if has_structured and attr_keys and v.attributes_json:
                    try:
                        d = json.loads(v.attributes_json)
                        for k in attr_keys:
                            val = str(d.get(k, "")).strip()
                            if val:
                                v_attrs.append({"name": k, "option": val})
                    except Exception:
                        pass
                if not v_attrs:
                    v_attrs = [{"name": "مشخصات", "option": v_title or f"تنوع #{v.id}"}]

                var_item: Dict[str, Any] = {
                    "regular_price": str(v.current_price_irr or 0),
                    "manage_stock": True,
                    "stock_quantity": max(0, v.stock_quantity or 0),
                    "status": "publish"
                    if (v.is_active and product.is_active)
                    else "private",
                    "attributes": v_attrs,
                    "meta_data": [
                        {
                            "key": usd_meta_key,
                            "value": str(v.base_price_usd or 0.0),
                        }
                    ],
                }
                if v.sku:
                    var_item["sku"] = v.sku
                if v.wholesale_price_irr:
                    var_item["meta_data"].append(
                        {
                            "key": "_wholesale_price",
                            "value": str(v.wholesale_price_irr),
                        }
                    )

                if v.wc_variation_id:
                    var_update.append({"id": v.wc_variation_id, **var_item})
                else:
                    var_create.append(var_item)

            batch_data = {}
            if var_create:
                batch_data["create"] = var_create
            if var_update:
                batch_data["update"] = var_update

            if batch_data:
                v_res = await cl.post(
                    f"/products/{wc_id}/variations/batch", json=batch_data
                )
                if v_res.status_code in [200, 201]:
                    created_vars = v_res.json().get("create", [])
                    for cv in created_vars:
                        cv_id = cv.get("id")
                        cv_attrs = cv.get("attributes", [])
                        cv_sku = cv.get("sku")
                        for pv in variations:
                            if pv.wc_variation_id:
                                continue
                            matched = False
                            if cv_sku and pv.sku and cv_sku == pv.sku:
                                matched = True
                            elif cv_attrs:
                                first_opt = cv_attrs[0].get("option")
                                if first_opt and pv.title.strip() == first_opt.strip():
                                    matched = True
                            if matched or len(var_create) == 1:
                                pv.wc_variation_id = cv_id
                                break
                    await _save()
                    logger.info(
                        f"Pushed {len(variations)} variations to WC product #{wc_id}"
                    )
                else:
                    logger.warning(
                        f"Failed batch variations on WC product #{wc_id}: {v_res.status_code} - {v_res.text}"
                    )

        return wc_id

    product_id = getattr(product, "id", None)
    try:
        if client is not None:
            return await _do_push(client)
        else:
            async with get_wc_client(conf) as cl:
                return await _do_push(cl)
    except Exception as e:
        try:
            await session.rollback()
        except Exception:
            pass
        logger.error(f"Error pushing product #{product_id} to WooCommerce: {e}")
        return None


async def delete_wc_product(
    wc_product_id: int, session: Optional[AsyncSession] = None
) -> bool:
    """
    Bi-directional: Deletes/trashes a product on WooCommerce when deleted in Bot/Admin.
    """
    if session is None:
        try:
            from app.database import AsyncSessionLocal
            async with AsyncSessionLocal() as s:
                conf = await get_wc_config(s)
        except Exception:
            conf = await get_wc_config(None)
    else:
        conf = await get_wc_config(session)

    if not conf.get("enabled") or not conf.get("url") or not wc_product_id:
        return False

    try:
        async with get_wc_client(conf) as client:
            resp = await client.delete(
                f"/products/{wc_product_id}", params={"force": True}
            )
            return resp.status_code in [200, 204]
    except Exception as e:
        logger.error(f"Failed to delete WC product #{wc_product_id}: {e}")
        return False


async def delete_wc_products_batch(
    wc_product_ids: list[int],
    session: Optional[AsyncSession] = None,
) -> int:
    """
    Bi-directional: Batch deletes products on WooCommerce using POST /products/batch {"delete": [...]}.
    Chunks requests into batches of 100 and executes asynchronously in the background.
    """
    if not wc_product_ids:
        return 0

    if session is None:
        try:
            from app.database import AsyncSessionLocal
            async with AsyncSessionLocal() as s:
                conf = await get_wc_config(s)
        except Exception:
            conf = await get_wc_config(None)
    else:
        conf = await get_wc_config(session)

    if not conf.get("enabled") or not conf.get("url"):
        return 0

    deleted_total = 0
    try:
        async with get_wc_client(conf) as client:
            chunk_size = 100
            for i in range(0, len(wc_product_ids), chunk_size):
                chunk = wc_product_ids[i : i + chunk_size]
                try:
                    resp = await client.post(
                        "/products/batch",
                        params={"force": True},
                        json={"delete": chunk},
                    )
                    if resp.status_code in [200, 201]:
                        data = resp.json()
                        deleted_total += len(data.get("delete", []))
                        logger.info(
                            f"WooCommerce batch deleted {len(chunk)} products successfully."
                        )
                    else:
                        logger.warning(
                            f"WooCommerce batch delete returned status {resp.status_code}: {resp.text[:200]}"
                        )
                except Exception as chunk_err:
                    logger.error(f"Error in WooCommerce batch delete chunk: {chunk_err}")
    except Exception as e:
        logger.error(f"Failed to run delete_wc_products_batch: {e}")
    return deleted_total


async def delete_wc_variation(
    parent_wc_id: int,
    wc_variation_id: int,
    session: Optional[AsyncSession] = None,
) -> bool:
    """
    Bi-directional: Deletes a variation on WooCommerce when deleted in Bot/Admin.
    """
    conf = await get_wc_config(session)
    if (
        not conf["enabled"]
        or not conf["url"]
        or not parent_wc_id
        or not wc_variation_id
    ):
        return False

    try:
        async with get_wc_client(conf) as client:
            resp = await client.delete(
                f"/products/{parent_wc_id}/variations/{wc_variation_id}",
                params={"force": True},
            )
            return resp.status_code in [200, 204]
    except Exception as e:
        logger.error(
            f"Failed to delete WC variation #{wc_variation_id} on parent #{parent_wc_id}: {e}"
        )
        return False


async def push_all_products_to_wc(
    session: AsyncSession,
    force_images: bool = True,
    client: Optional[WooCommerceClient] = None,
) -> Dict[str, Any]:
    """
    Pushes all local products (and their categories, brands, images, variations) to WooCommerce.
    Used when WooCommerce is empty, or when triggered manually by admin.
    """
    conf = await get_wc_config(session)
    if not conf["enabled"]:
        return {"success": False, "message": "یکپارچه‌سازی ووکامرس غیرفعال است."}
    if not conf["url"] or not conf["consumer_key"] or not conf["consumer_secret"]:
        return {
            "success": False,
            "message": "اطلاعات اتصال به ووکامرس در تنظیمات تکمیل نشده است.",
        }

    stmt = select(Product.id).order_by(Product.id.asc())
    res = await session.execute(stmt)
    product_ids = res.scalars().all()

    if not product_ids:
        return {
            "success": True,
            "pushed": 0,
            "created": 0,
            "updated": 0,
            "failed": 0,
            "message": "هیچ محصولی در دیتابیس محلی برای ارسال یافت نشد.",
        }

    created_count = 0
    updated_count = 0
    failed_count = 0
    cat_cache: Dict[str, int] = {}

    async def _run_push(cl: WooCommerceClient) -> Dict[str, Any]:
        nonlocal created_count, updated_count, failed_count
        for pid in product_ids:
            p = await session.get(Product, pid)
            if not p:
                continue
            was_new = p.wc_product_id is None
            try:
                wc_id = await push_product_to_wc(
                    session=session,
                    product=p,
                    force_images=force_images,
                    client=cl,
                    cat_cache=cat_cache,
                    commit=False,
                )
                if wc_id:
                    if was_new:
                        created_count += 1
                    else:
                        updated_count += 1
                else:
                    failed_count += 1
            except Exception as p_err:
                logger.error(
                    f"Error pushing product #{p.id} ({p.title}) to WC: {p_err}"
                )
                failed_count += 1

        await session.commit()
        total_pushed = created_count + updated_count
        msg = (
            f"عملیات ارسال به ووکامرس پایان یافت: {total_pushed} محصول با موفقیت منتقل شدند "
            f"({created_count} جدید، {updated_count} به‌روزرسانی)."
        )
        if failed_count > 0:
            msg += f" ({failed_count} کالا با خطا مواجه شدند)."

        return {
            "success": True,
            "pushed": total_pushed,
            "created": created_count,
            "updated": updated_count,
            "failed": failed_count,
            "message": msg,
        }

    try:
        if client is not None:
            return await _run_push(client)
        else:
            async with get_wc_client(conf) as cl:
                return await _run_push(cl)
    except Exception as e:
        logger.error(f"Fatal error during push_all_products_to_wc: {e}")
        return {
            "success": False,
            "message": f"خطا در ارسال کلی محصولات به ووکامرس: {e}",
        }


async def update_wc_order_status(
    session: AsyncSession, order_id: int, new_status: str
) -> bool:
    """
    Bi-directional: Updates order status on WooCommerce when approved/shipped/cancelled in Bot.
    """
    conf = await get_wc_config(session)
    if not conf["enabled"] or not conf["url"]:
        return False

    res = await session.execute(select(Order).where(Order.id == order_id))
    order = res.scalar_one_or_none()
    if not order:
        return False

    if not order.wc_order_id:
        wc_id = await push_order_to_wc(session, order_id)
        if not wc_id:
            return False

    status_map = {
        "APPROVED": "processing",
        "PAID": "processing",
        "SHIPPED": "completed",
        "CANCELLED": "cancelled",
        "REJECTED": "cancelled",
    }
    wc_status = status_map.get(new_status, "processing")

    try:
        async with get_wc_client(conf) as client:
            resp = await client.put(
                f"/orders/{order.wc_order_id}", json={"status": wc_status}
            )
            if resp.status_code == 200:
                logger.info(
                    f"Updated order #{order.order_number} status to '{wc_status}' in WooCommerce."
                )
                return True
            else:
                logger.warning(
                    f"Failed to update WC order status: {resp.status_code} - {resp.text}"
                )
                return False
    except Exception as e:
        logger.error(f"Error updating WC order status: {e}")
        return False


async def push_order_to_wc(session: AsyncSession, order_id: int) -> Optional[int]:
    """
    Creates a corresponding order in WooCommerce when an order is finalized in the bot.
    """
    conf = await get_wc_config(session)
    if not conf["enabled"] or not conf["url"]:
        return None

    res = await session.execute(select(Order).where(Order.id == order_id))
    order = res.scalar_one_or_none()
    if not order:
        return None

    # Prepare line items
    line_items = []
    for it in order.items:
        if it.product and it.product.wc_product_id:
            item_data = {
                "product_id": it.product.wc_product_id,
                "quantity": it.quantity,
                "total": str(it.total_price_irr),
            }
            if it.variation_id and it.variation and it.variation.wc_variation_id:
                item_data["variation_id"] = it.variation.wc_variation_id
            line_items.append(item_data)
        else:
            line_items.append(
                {
                    "name": it.display_name,
                    "quantity": it.quantity,
                    "total": str(it.total_price_irr),
                }
            )

    if not line_items:
        return None

    # Parse customer name
    name_parts = (order.customer_name or "کاربر تلگرام").split(maxsplit=1)
    first_name = name_parts[0]
    last_name = name_parts[1] if len(name_parts) > 1 else ""

    payload = {
        "payment_method": "telegram_bot",
        "payment_method_title": f"خرید تلگرام ({order.currency} - {order.payment_gateway})",
        "set_paid": True,
        "billing": {
            "first_name": first_name,
            "last_name": last_name,
            "address_1": order.shipping_address or "",
            "phone": order.phone_number or "",
            "postcode": order.postal_code or "",
            "country": "IR",
        },
        "shipping": {
            "first_name": first_name,
            "last_name": last_name,
            "address_1": order.shipping_address or "",
            "phone": order.phone_number or "",
            "postcode": order.postal_code or "",
            "country": "IR",
        },
        "line_items": line_items,
        "customer_note": f"ثبت‌شده از طریق ربات تلگرام. شماره سفارش: {order.order_number}",
    }

    if order.shipping_cost_irr and order.shipping_cost_irr > 0:
        payload["shipping_lines"] = [
            {
                "method_id": "flat_rate",
                "method_title": order.shipping_method_title or "ارسال",
                "total": str(order.shipping_cost_irr),
            }
        ]

    try:
        async with get_wc_client(conf) as client:
            resp = await client.post("/orders", json=payload)
            if resp.status_code in [200, 201]:
                wc_order = resp.json()
                wc_order_id = wc_order.get("id")
                order.wc_order_id = wc_order_id
                await session.commit()
                logger.info(
                    f"Order #{order.order_number} successfully pushed to WooCommerce with WC Order ID #{wc_order_id}"
                )
                return wc_order_id
            else:
                logger.warning(
                    f"Failed to push order to WooCommerce: status {resp.status_code}: {resp.text}"
                )
                return None
    except Exception as e:
        logger.error(f"Error pushing order to WooCommerce: {e}")
        return None


async def handle_wc_webhook(
    topic: str, payload: dict, session: AsyncSession
) -> Dict[str, Any]:
    """
    Handle real-time webhooks from WooCommerce:
    - product.updated, product.created (syncs title, description, images, categories, brands, tags, pricing, stock)
    - product.deleted, product.restored
    - category.created, category.updated, category.deleted
    """
    logger.info(f"Received WooCommerce webhook topic: {topic}")
    rate, margin, fee = await get_pricing_config(session)
    conf = await get_wc_config(session)

    if topic in ["product.updated", "product.created"]:
        wc_id = payload.get("id")
        if not wc_id:
            return {"status": "ignored", "reason": "missing_id"}

        title = payload.get("name", "").strip()
        if not title:
            return {"status": "ignored", "reason": "missing_title"}

        sku = payload.get("sku") or ""
        raw_desc = payload.get("short_description") or payload.get("description") or ""
        clean_desc = clean_wc_html(raw_desc)

        stock_quantity = payload.get("stock_quantity") or 0
        stock_status = payload.get("stock_status", "instock")

        # 1. Image: extract and download to local storage so no manual upload is needed
        images = payload.get("images", [])
        raw_image_url = None
        if images and isinstance(images, list):
            first_img = images[0]
            raw_image_url = (
                first_img.get("src") if isinstance(first_img, dict) else str(first_img)
            )

        image_url = None
        if raw_image_url:
            image_url = await download_wc_image(raw_image_url, wc_id)

        # 2. Brand: extract and ensure in Brand table
        brand = extract_brand_from_wc_data(payload)
        if brand:
            await ensure_brand_in_db(session, brand)

        # 3. Category: match or create in Category table
        cat_id = None
        wc_cats = payload.get("categories", [])
        if wc_cats and isinstance(wc_cats, list):
            first_cat = wc_cats[0]
            local_c = await ensure_wc_category(session, first_cat, {})
            if local_c:
                cat_id = local_c.id

        # 4. Tags
        wc_tags = payload.get("tags", [])
        tag_names = [
            t.get("name") for t in wc_tags if isinstance(t, dict) and t.get("name")
        ]
        tags_str = ", ".join(tag_names) if tag_names else None

        # 5. Extract USD price
        usd_price = None
        meta_data = payload.get("meta_data", [])
        meta_key = conf.get("usd_meta_key", "_usd_price")

        for m in meta_data:
            if isinstance(m, dict) and m.get("key") in [
                meta_key,
                "_usd_price",
                "base_price_usd",
                "usd_price",
            ]:
                try:
                    val = float(str(m.get("value")).replace(",", "").strip())
                    if val > 0:
                        usd_price = val
                        break
                except (ValueError, TypeError):
                    pass

        if usd_price is None:
            reg_price_str = payload.get("regular_price") or payload.get("price") or ""
            try:
                reg_num = float(str(reg_price_str).strip())
                if 0 < reg_num <= 500:
                    usd_price = reg_num
                else:
                    usd_price = (
                        round(reg_num / rate, 2) if (reg_num > 0 and rate > 0) else 10.0
                    )
            except (ValueError, TypeError):
                usd_price = 10.0

        current_price = compute_toman_price(usd_price, rate, margin, fee)

        is_active = payload.get("status") != "trash" and stock_status != "outofstock"

        res = await session.execute(
            select(Product).where(Product.wc_product_id == wc_id)
        )
        prod = res.scalar_one_or_none()
        if prod:
            prod.title = title
            prod.wc_sku = sku
            if clean_desc:
                prod.description = clean_desc
            if image_url:
                prod.image_url = image_url
            if cat_id:
                prod.category_id = cat_id
            if brand:
                prod.brand = brand
            if tags_str:
                prod.tags = tags_str
            prod.base_price_usd = usd_price
            prod.current_price_irr = current_price
            prod.stock_quantity = max(0, stock_quantity)
            prod.is_active = is_active
            prod.wc_sync_at = datetime.now(timezone.utc).replace(tzinfo=None)
        else:
            prod = Product(
                wc_product_id=wc_id,
                wc_sku=sku,
                title=title,
                brand=brand,
                tags=tags_str,
                description=clean_desc,
                base_price_usd=usd_price,
                current_price_irr=current_price,
                stock_quantity=max(0, stock_quantity),
                image_url=image_url,
                category_id=cat_id,
                is_active=is_active,
                wc_sync_at=datetime.now(timezone.utc).replace(tzinfo=None),
            )
            session.add(prod)

        # Variations handling if variable product and variations payload present
        if payload.get("type") == "variable":
            prod.product_type = "variable"
            variations_data = payload.get("variations", [])
            if variations_data and isinstance(variations_data, list):
                await session.flush()
                for v_item in variations_data:
                    if isinstance(v_item, dict):
                        var_id = v_item.get("id")
                        if var_id:
                            v_res = await session.execute(
                                select(ProductVariation).where(
                                    ProductVariation.wc_variation_id == var_id
                                )
                            )
                            var_obj = v_res.scalar_one_or_none()
                            v_stock = v_item.get("stock_quantity") or 0
                            if var_obj:
                                var_obj.stock_quantity = max(0, v_stock)
                                var_obj.is_active = (
                                    v_item.get("stock_status") != "outofstock"
                                )

        await session.commit()
        return {
            "status": "synced",
            "wc_id": wc_id,
            "title": title,
            "brand": brand,
            "category_id": cat_id,
            "image_url": prod.image_url,
        }

    elif topic == "product.deleted":
        wc_id = payload.get("id")
        if wc_id:
            res = await session.execute(
                select(Product).where(Product.wc_product_id == wc_id)
            )
            prod = res.scalar_one_or_none()
            if prod:
                prod.is_active = False
                await session.commit()
                return {"status": "deactivated", "wc_id": wc_id}

    elif topic == "product.restored":
        wc_id = payload.get("id")
        if wc_id:
            res = await session.execute(
                select(Product).where(Product.wc_product_id == wc_id)
            )
            prod = res.scalar_one_or_none()
            if prod:
                prod.is_active = True
                await session.commit()
                return {"status": "restored", "wc_id": wc_id}

    elif topic in ["category.created", "category.updated"]:
        cat_obj = await ensure_wc_category(session, payload, {})
        await session.commit()
        return {
            "status": "category_synced",
            "cat_id": payload.get("id"),
            "local_id": cat_obj.id if cat_obj else None,
        }

    elif topic == "category.deleted":
        cat_name = (payload.get("name") or "").strip()
        if cat_name:
            res = await session.execute(
                select(Category).where(Category.name == cat_name)
            )
            c = res.scalar_one_or_none()
            if c:
                c.is_active = False
                await session.commit()
                return {"status": "category_deactivated", "cat_name": cat_name}

    return {"status": "unhandled_topic"}
