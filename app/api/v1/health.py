"""Health and database readiness endpoint."""

from typing import Literal

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class DatabaseHealth(BaseModel):
    """MongoDB connectivity and replica-set readiness payload."""

    connected: bool
    is_replica_set: bool
    replica_set_name: str | None = None
    primary: bool
    error: str | None = None


class HealthResponse(BaseModel):
    """Top-level `/health` response payload."""

    status: Literal["ok", "degraded"]
    service: str
    environment: str
    database: DatabaseHealth


@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request) -> JSONResponse:
    """Verify application liveness and MongoDB connectivity/readiness."""
    settings = request.app.state.settings
    db_manager = request.app.state.db_manager
    topology = await db_manager.check_topology()

    is_ready = topology.connected and (
        topology.is_replica_set or not settings.mongodb_require_replica_set
    )
    payload = HealthResponse(
        status="ok" if is_ready else "degraded",
        service=settings.app_name,
        environment=settings.app_env,
        database=DatabaseHealth(
            connected=topology.connected,
            is_replica_set=topology.is_replica_set,
            replica_set_name=topology.replica_set_name,
            primary=topology.primary,
            error=topology.error,
        ),
    )
    code = status.HTTP_200_OK if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content=payload.model_dump())
