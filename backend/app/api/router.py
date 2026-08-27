from fastapi import APIRouter

from app.api.routes import (
    buyer,
    health,
    merchant,
    negotiation,
    payments,
    policy,
    products,
    risk,
    transactions,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(products.router)
api_router.include_router(buyer.router)
api_router.include_router(merchant.router)
api_router.include_router(negotiation.router)
api_router.include_router(risk.router)
api_router.include_router(policy.router)
api_router.include_router(transactions.router)
api_router.include_router(payments.router)
