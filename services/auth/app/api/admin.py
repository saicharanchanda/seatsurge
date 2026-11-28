"""Admin-only routes. The whole router requires role=admin (401 if logged out, 403 for users)."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import DbSession
from app.services import accounts
from seatsurge_common.auth import require_role

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_role("admin"))])


class UserCount(BaseModel):
    users: int


@router.get("/users/count", response_model=UserCount)
async def user_count(db: DbSession) -> UserCount:
    return UserCount(users=await accounts.count_users(db))
