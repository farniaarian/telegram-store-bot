from pathlib import Path
from fastapi.templating import Jinja2Templates
from app.config import settings

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# Inject global branding and settings to all Jinja2 templates
templates.env.globals.update({
    "settings": settings,
    "store_name": getattr(settings, "STORE_NAME", "My Online Store"),
    "store_brand_icon": getattr(settings, "STORE_BRAND_ICON", "🛍️"),
    "store_slogan": getattr(settings, "STORE_SLOGAN", "Premium Quality Products with Worldwide Delivery"),
})
