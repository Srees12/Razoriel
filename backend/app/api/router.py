from fastapi import APIRouter

from app.api.routes import buyer, health, merchant, products

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(products.router)
api_router.include_router(buyer.router)
api_router.include_router(merchant.router)
