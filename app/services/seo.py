import re
import html
from typing import List, Optional, Any
from datetime import datetime, timezone
from app.config import settings


def persian_slugify(text: str) -> str:
    """
    Generate an SEO-friendly URL slug from Persian and alphanumeric text.
    Preserves Persian/Arabic characters, converts spaces and symbols to hyphens,
    and removes duplicate hyphens.
    """
    if not text:
        return ""
    text = text.strip().lower()
    # Normalize Persian characters
    text = text.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه")
    # Replace non-word characters (excluding Persian letters, Arabic letters, digits, and hyphens)
    text = re.sub(r"[^\w\u0600-\u06FF\s-]", "", text)
    # Replace whitespace and underscores with a single hyphen
    text = re.sub(r"[\s_]+", "-", text)
    # Remove consecutive hyphens
    text = re.sub(r"-+", "-", text)
    # Strip leading and trailing hyphens
    return text.strip("-")


def clean_description_meta(text: Optional[str], max_length: int = 160) -> str:
    """Clean HTML tags and whitespace, truncate to optimal meta description length (160 chars)"""
    if not text:
        return settings.STORE_DESCRIPTION
    # Strip HTML tags
    clean = re.sub(r"<[^>]+>", " ", text)
    # Clean up whitespace
    clean = " ".join(clean.split())
    # Unescape HTML entities
    clean = html.unescape(clean)
    if len(clean) > max_length:
        return clean[:max_length].rsplit(" ", 1)[0] + "..."
    return clean


def generate_product_schema(
    product, base_url: str, reviews: Optional[List] = None
) -> dict:
    """
    Generate Schema.org Product JSON-LD structured data for Google Rich Results.
    """
    slug = persian_slugify(product.title)
    product_url = (
        f"{base_url.rstrip('/')}/product/{product.id}-{slug}"
        if slug
        else f"{base_url.rstrip('/')}/product/{product.id}"
    )

    # Image resolution
    image_url = product.image_url
    if image_url and not image_url.startswith("http"):
        image_url = f"{base_url.rstrip('/')}/{image_url.lstrip('/')}"
    elif not image_url:
        image_url = f"{base_url.rstrip('/')}/static/images/default-product.png"

    # Price & Stock
    is_in_stock = getattr(
        product, "is_in_stock", (getattr(product, "stock_quantity", 0) or 0) > 0
    )
    price = (
        product.min_price_irr
        if getattr(product, "is_variable", False)
        else (getattr(product, "current_price_irr", 0) or 0)
    )

    schema = {
        "@context": "https://schema.org/",
        "@type": "Product",
        "name": product.title,
        "image": [image_url],
        "description": clean_description_meta(
            product.description or product.title, 200
        ),
        "sku": f"PRD-{product.id}"
        if not getattr(product, "wc_sku", None)
        else product.wc_sku,
        "offers": {
            "@type": "Offer",
            "url": product_url,
            "priceCurrency": "IRT",
            "price": str(price),
            "priceValidUntil": "2030-12-31",
            "itemCondition": "https://schema.org/NewCondition",
            "availability": "https://schema.org/InStock"
            if is_in_stock
            else "https://schema.org/OutOfStock",
            "seller": {"@type": "Organization", "name": settings.STORE_NAME},
        },
    }

    if product.brand:
        schema["brand"] = {"@type": "Brand", "name": product.brand}

    # AggregateRating if reviews exist
    if reviews and len(reviews) > 0:
        ratings = [r.rating for r in reviews if getattr(r, "rating", None)]
        if ratings:
            avg_rating = sum(ratings) / len(ratings)
            schema["aggregateRating"] = {
                "@type": "AggregateRating",
                "ratingValue": f"{avg_rating:.1f}",
                "reviewCount": str(len(ratings)),
                "bestRating": "5",
                "worstRating": "1",
            }

    return schema


def generate_breadcrumb_schema(crumbs: List[Any], base_url: str = "") -> dict:
    """
    Generate Schema.org BreadcrumbList JSON-LD structured data.
    crumbs: list of dicts with 'name' and 'url' or tuples (name, url)
    """
    items = []
    for idx, c in enumerate(crumbs, start=1):
        if isinstance(c, (list, tuple)):
            name, url = c[0], c[1]
        else:
            name, url = c.get("name", ""), c.get("url", "")
        if base_url and not url.startswith("http"):
            url = f"{base_url.rstrip('/')}/{url.lstrip('/')}"
        items.append({"@type": "ListItem", "position": idx, "name": name, "item": url})

    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": items,
    }


def generate_website_schema(base_url: str) -> dict:
    """
    Generate Schema.org WebSite JSON-LD with Sitelinks Searchbox action.
    """
    clean_base = base_url.rstrip("/")
    return {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": settings.STORE_NAME,
        "url": clean_base,
        "description": settings.STORE_DESCRIPTION,
        "potentialAction": {
            "@type": "SearchAction",
            "target": f"{clean_base}/products?q={{search_term_string}}",
            "query-input": "required name=search_term_string",
        },
    }


def generate_organization_schema(base_url: str) -> dict:
    """
    Generate Schema.org Organization JSON-LD.
    """
    clean_base = base_url.rstrip("/")
    return {
        "@context": "https://schema.org",
        "@type": "Organization",
        "name": settings.STORE_NAME,
        "url": clean_base,
        "logo": f"{clean_base}/static/images/logo.png",
        "contactPoint": {
            "@type": "ContactPoint",
            "telephone": settings.STORE_PHONE,
            "contactType": "customer service",
            "areaServed": "IR",
            "availableLanguage": ["Persian"],
        },
        "address": {
            "@type": "PostalAddress",
            "streetAddress": settings.STORE_ADDRESS,
            "addressCountry": "IR",
        },
    }


def generate_sitemap_xml(
    products: List, categories: List, brands: List[str], base_url: str
) -> str:
    """
    Generate dynamic Google-compliant XML sitemap (sitemap.xml) with image extensions.
    """
    clean_base = base_url.rstrip("/")
    now_str = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d")

    xml_lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">',
    ]

    # 1. Homepage
    xml_lines.append(f"""  <url>
    <loc>{clean_base}/</loc>
    <lastmod>{now_str}</lastmod>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>""")

    # 2. Products Catalog
    xml_lines.append(f"""  <url>
    <loc>{clean_base}/products</loc>
    <lastmod>{now_str}</lastmod>
    <changefreq>daily</changefreq>
    <priority>0.9</priority>
  </url>""")

    # 3. Order Tracking
    xml_lines.append(f"""  <url>
    <loc>{clean_base}/order-track</loc>
    <changefreq>weekly</changefreq>
    <priority>0.5</priority>
  </url>""")

    # 4. Categories
    for c in categories:
        slug = persian_slugify(c.name)
        cat_url = (
            f"{clean_base}/category/{c.id}-{slug}"
            if slug
            else f"{clean_base}/category/{c.id}"
        )
        xml_lines.append(f"""  <url>
    <loc>{cat_url}</loc>
    <changefreq>weekly</changefreq>
    <priority>0.8</priority>
  </url>""")

    # 5. Brands
    for b in brands:
        if not b:
            continue
        b_slug = persian_slugify(b)
        b_url = f"{clean_base}/brand/{b_slug}"
        xml_lines.append(f"""  <url>
    <loc>{b_url}</loc>
    <changefreq>weekly</changefreq>
    <priority>0.7</priority>
  </url>""")

    # 6. Active Products
    for p in products:
        if not getattr(p, "is_active", True):
            continue
        p_slug = persian_slugify(p.title)
        p_url = (
            f"{clean_base}/product/{p.id}-{p_slug}"
            if p_slug
            else f"{clean_base}/product/{p.id}"
        )
        p_updated = (
            p.updated_at.strftime("%Y-%m-%d")
            if getattr(p, "updated_at", None)
            else now_str
        )

        image_tag = ""
        if p.image_url:
            img = (
                p.image_url
                if p.image_url.startswith("http")
                else f"{clean_base}/{p.image_url.lstrip('/')}"
            )
            image_tag = f"""
    <image:image>
      <image:loc>{html.escape(img)}</image:loc>
      <image:title>{html.escape(p.title)}</image:title>
    </image:image>"""

        xml_lines.append(f"""  <url>
    <loc>{p_url}</loc>
    <lastmod>{p_updated}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.8</priority>{image_tag}
  </url>""")

    xml_lines.append("</urlset>")
    return "\n".join(xml_lines)
