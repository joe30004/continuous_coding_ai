from fastapi import HTTPException, status
from temporalio.client import Client

from app.config import get_settings


async def get_temporal_client() -> Client:
    settings = get_settings()
    try:
        return await Client.connect(
            settings.temporal_address,
            namespace=settings.temporal_namespace,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Failed to connect to Temporal server: {exc}",
        ) from exc
