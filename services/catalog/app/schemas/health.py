from typing import Literal

from pydantic import BaseModel

CheckStatus = Literal["ok", "error", "timeout"]


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    """Body of /readyz for both 200 and 503, so operators can see which dependency is down."""

    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckStatus]
