import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger("razoriel")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Razoriel API",
        version="0.1.0",
        description=(
            "Razoriel is an experimental agentic commerce platform built for the "
            "Razorpay Buildathon 2026. It is not an official Razorpay product and "
            "only uses Razorpay test/sandbox infrastructure."
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix="/api")

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        """Never leak stack traces to clients; log them server-side instead."""
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "Something went wrong. The request was safely aborted."},
        )

    return app


app = create_app()
