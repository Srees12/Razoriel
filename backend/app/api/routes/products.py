import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.discovery import MAX_RESULTS, DiscoveryResult, ProductMatch, ProductQuery
from app.services import discovery

router = APIRouter(prefix="/products", tags=["discovery"])

DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=DiscoveryResult)
def search_products(
    session: DbSession,
    category: Annotated[str | None, Query(max_length=80)] = None,
    keyword: Annotated[list[str] | None, Query()] = None,
    max_price: Annotated[int | None, Query(ge=0, description="Budget cap in paise")] = None,
    min_price: Annotated[int | None, Query(ge=0)] = None,
    size: Annotated[str | None, Query(max_length=16)] = None,
    max_delivery_days: Annotated[int | None, Query(ge=1, le=60)] = None,
    min_rating: Annotated[float | None, Query(ge=0, le=5)] = None,
    require_in_stock: bool = True,
    require_online_merchant: bool = True,
    limit: Annotated[int, Query(ge=1, le=MAX_RESULTS)] = 5,
) -> DiscoveryResult:
    try:
        query = ProductQuery(
            category=category,
            keywords=keyword or [],
            max_price=max_price,
            min_price=min_price,
            size=size,
            max_delivery_days=max_delivery_days,
            min_rating=min_rating,
            require_in_stock=require_in_stock,
            require_online_merchant=require_online_merchant,
            limit=limit,
        ).validated()
    except (ValidationError, ValueError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return discovery.search_products(session, query)


@router.get("/categories", response_model=list[str])
def list_categories(session: DbSession) -> list[str]:
    return discovery.list_categories(session)


@router.get("/{product_id}", response_model=ProductMatch)
def get_product(product_id: uuid.UUID, session: DbSession) -> ProductMatch:
    product = discovery.get_product(session, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found.")
    return product
