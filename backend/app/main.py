"""Entry point for the RELAY backend application."""

from fastapi import FastAPI

from backend.app.api.donations import router as donations_router
from backend.app.api.health import router as health_router
from backend.app.api.intake import router as intake_router
from backend.app.api.matching import router as matching_router
from backend.app.api.proposals import router as proposals_router
from backend.app.api.transports import router as transports_router
from backend.app.api.intake_photo import router as photo_intake_router

from backend.app.api.intake_conversations import (
    router as intake_conversations_router,
)
from backend.app.api.knowledge import router as knowledge_router


def create_app() -> FastAPI:
    application = FastAPI(
        title="RELAY API",
        description="Human-supervised surplus-food rescue coordination.",
        version="0.1.0",
    )

    application.include_router(health_router, prefix="/api/v1")
    application.include_router(donations_router, prefix="/api/v1")
    application.include_router(intake_router, prefix="/api/v1")
    application.include_router(
        intake_conversations_router,
        prefix="/api/v1",
    )
    application.include_router(knowledge_router, prefix="/api/v1")
    application.include_router(matching_router, prefix="/api/v1")
    application.include_router(proposals_router, prefix="/api/v1")
    application.include_router(transports_router, prefix="/api/v1")
    application.include_router(photo_intake_router, prefix="/api/v1")

    return application


app = create_app()