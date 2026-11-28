from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import readiness_checks, settings_dep
from app.schemas.health import LivenessResponse, ReadinessResponse
from app.services.health import Check, check_readiness
from app.settings import Settings

router = APIRouter(tags=["health"])


@router.get("/healthz", response_model=LivenessResponse)
async def healthz() -> LivenessResponse:
    """Liveness: the process is up and serving. Never checks dependencies (that would restart
    healthy pods when the DB blips)."""
    return LivenessResponse()


@router.get(
    "/readyz",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse, "description": "A dependency is unavailable"}},
)
async def readyz(
    response: Response,
    checks: Annotated[dict[str, Check], Depends(readiness_checks)],
    settings: Annotated[Settings, Depends(settings_dep)],
) -> ReadinessResponse:
    """Readiness: can this replica serve traffic right now? Checks Postgres and Redis."""
    report = await check_readiness(checks, timeout_s=settings.readiness_timeout_s)
    if report.status != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return report
