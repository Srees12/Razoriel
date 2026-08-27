from fastapi import APIRouter

from app.schemas.payment import PaymentConfigView
from app.services import payment as payment_service

router = APIRouter(prefix="/payments", tags=["payments"])


@router.get("/config", response_model=PaymentConfigView)
def payment_config() -> PaymentConfigView:
    """Tell the browser which provider is live and, for Razorpay, the public key id.

    The key secret is never served: it exists only inside `app.services.razorpay_client`,
    which is also the only thing that can produce a signature.
    """
    return payment_service.config()
