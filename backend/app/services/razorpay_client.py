"""Razorpay TEST API access.

A deliberately small surface: create an order, read a payment back, capture it, and check
a checkout signature. Everything here talks to `https://api.razorpay.com/v1` with the test
key pair; the keys never leave this module, are never logged, and are never sent to a
model or a browser (the key *id* is public by design and is surfaced separately for
Checkout — the secret is not).

Razoriel does not implement a card charge: no server-side API can move money without the
cardholder completing Checkout, and pretending otherwise would be the same dishonesty as
labelling a simulation as real. So the server creates the order, the customer completes
Checkout, and the callback signature — HMAC-SHA256 of `order_id|payment_id` under the key
secret — is what proves the payment belongs to this order before anything is marked paid.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import get_settings

logger = logging.getLogger(__name__)

API_BASE_URL = "https://api.razorpay.com/v1"
TIMEOUT_SECONDS = 20.0


class RazorpayError(RuntimeError):
    """A Razorpay call failed. `code` is safe to persist; it carries no credentials."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class RazorpayOrder:
    id: str
    amount: int
    currency: str
    status: str


@dataclass(frozen=True)
class RazorpayPayment:
    id: str
    order_id: str | None
    amount: int
    currency: str
    status: str
    error_code: str | None = None
    error_description: str | None = None

    @property
    def captured(self) -> bool:
        return self.status == "captured"

    @property
    def authorized(self) -> bool:
        return self.status == "authorized"


class RazorpayApi(Protocol):
    """What the gateway needs from Razorpay. Tests substitute this wholesale."""

    def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: dict[str, str]
    ) -> RazorpayOrder: ...

    def fetch_payment(self, payment_id: str) -> RazorpayPayment: ...

    def capture_payment(
        self, payment_id: str, *, amount: int, currency: str
    ) -> RazorpayPayment: ...

    def verify_checkout_signature(
        self, *, order_id: str, payment_id: str, signature: str
    ) -> bool: ...


def _as_int(value: object, field: str) -> int:
    if isinstance(value, int):
        return value
    raise RazorpayError("MALFORMED_RESPONSE", f"Razorpay returned no integer {field}.")


def _as_str(value: object, field: str) -> str:
    if isinstance(value, str):
        return value
    raise RazorpayError("MALFORMED_RESPONSE", f"Razorpay returned no {field}.")


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _order_from(body: dict[str, object]) -> RazorpayOrder:
    return RazorpayOrder(
        id=_as_str(body.get("id"), "order id"),
        amount=_as_int(body.get("amount"), "amount"),
        currency=_as_str(body.get("currency"), "currency"),
        status=_as_str(body.get("status"), "status"),
    )


def _payment_from(body: dict[str, object]) -> RazorpayPayment:
    error_code = _optional_str(body.get("error_code"))
    return RazorpayPayment(
        id=_as_str(body.get("id"), "payment id"),
        order_id=_optional_str(body.get("order_id")),
        amount=_as_int(body.get("amount"), "amount"),
        currency=_as_str(body.get("currency"), "currency"),
        status=_as_str(body.get("status"), "status"),
        error_code=error_code,
        error_description=_optional_str(body.get("error_description")),
    )


class RazorpayHttpApi:
    """The real client. One `httpx.Client`, basic auth, no retries of its own.

    Retrying is the payment service's job and is bounded by policy, so a transport that
    quietly repeats a request would undermine the attempt budget.
    """

    def __init__(
        self,
        key_id: str,
        key_secret: str,
        *,
        base_url: str = API_BASE_URL,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not key_id or not key_secret:
            raise RazorpayError("NOT_CONFIGURED", "Razorpay keys are not configured.")
        self._key_secret = key_secret
        self._client = httpx.Client(
            base_url=base_url,
            auth=(key_id, key_secret),
            timeout=TIMEOUT_SECONDS,
            transport=transport,
        )

    def _post(self, path: str, payload: dict[str, object]) -> dict[str, object]:
        return self._send("POST", path, payload)

    def _get(self, path: str) -> dict[str, object]:
        return self._send("GET", path, None)

    def _send(
        self, method: str, path: str, payload: dict[str, object] | None
    ) -> dict[str, object]:
        try:
            response = self._client.request(method, path, json=payload)
        except httpx.HTTPError as error:
            # The message may contain the URL but never the secret; httpx does not echo auth.
            raise RazorpayError("NETWORK_ERROR", f"Razorpay is unreachable: {error}") from error
        body = self._decode(response)
        if response.is_success:
            return body
        raise self._error_from(response.status_code, body)

    @staticmethod
    def _decode(response: httpx.Response) -> dict[str, object]:
        try:
            body = response.json()
        except ValueError:
            return {}
        return body if isinstance(body, dict) else {}

    @staticmethod
    def _error_from(status_code: int, body: dict[str, object]) -> RazorpayError:
        error = body.get("error")
        code = f"HTTP_{status_code}"
        message = "Razorpay rejected the request."
        if isinstance(error, dict):
            code = _optional_str(error.get("code")) or code
            message = _optional_str(error.get("description")) or message
        return RazorpayError(code, message)

    def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: dict[str, str]
    ) -> RazorpayOrder:
        # `receipt` is the idempotency key: Razorpay stores it against the order, so a
        # duplicate is traceable to the attempt that produced it.
        body = self._post(
            "/orders",
            {
                "amount": amount,
                "currency": currency,
                "receipt": receipt[:40],
                "payment_capture": 1,
                "notes": notes,
            },
        )
        return _order_from(body)

    def fetch_payment(self, payment_id: str) -> RazorpayPayment:
        return _payment_from(self._get(f"/payments/{payment_id}"))

    def capture_payment(self, payment_id: str, *, amount: int, currency: str) -> RazorpayPayment:
        body = self._post(
            f"/payments/{payment_id}/capture", {"amount": amount, "currency": currency}
        )
        return _payment_from(body)

    def verify_checkout_signature(
        self, *, order_id: str, payment_id: str, signature: str
    ) -> bool:
        return verify_signature(
            secret=self._key_secret, payload=f"{order_id}|{payment_id}", signature=signature
        )


def verify_signature(*, secret: str, payload: str, signature: str) -> bool:
    """Razorpay's documented check: HMAC-SHA256 hex digest, compared in constant time."""
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def build_api() -> RazorpayApi:
    settings = get_settings()
    return RazorpayHttpApi(settings.razorpay_key_id, settings.razorpay_key_secret)
