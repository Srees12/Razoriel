from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    environment: str
    demo_mode: bool
    database: str
    payment_mode: str
    llm_configured: bool
