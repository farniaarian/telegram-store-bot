from fastapi import APIRouter
from app.web.routes.auth import router as auth_router
from app.web.routes.dashboard import router as dashboard_router
from app.web.routes.products import router as products_router
from app.web.routes.cards import router as cards_router
from app.web.routes.orders import router as orders_router
from app.web.routes.settings import router as settings_router
from app.web.routes.shipping import router as shipping_router
from app.web.routes.coupons import router as coupons_router
from app.web.routes.users import router as users_router
from app.web.routes.broadcast import router as broadcast_router
from app.web.routes.admins import router as admins_router
from app.web.routes.channel import router as channel_router
from app.web.routes.tickets import router as tickets_router
from app.web.routes.reviews import router as reviews_router
from app.web.routes.storefront_admin import router as storefront_admin_router
from app.web.routes.taxonomy_admin import router as taxonomy_admin_router

admin_router = APIRouter(prefix="/admin")
admin_router.include_router(auth_router)
admin_router.include_router(dashboard_router)
admin_router.include_router(products_router)
admin_router.include_router(cards_router)
admin_router.include_router(orders_router)
admin_router.include_router(settings_router)
admin_router.include_router(shipping_router)
admin_router.include_router(coupons_router)
admin_router.include_router(users_router)
admin_router.include_router(broadcast_router)
admin_router.include_router(admins_router)
admin_router.include_router(channel_router)
admin_router.include_router(tickets_router)
admin_router.include_router(reviews_router)
admin_router.include_router(storefront_admin_router)
admin_router.include_router(taxonomy_admin_router)
