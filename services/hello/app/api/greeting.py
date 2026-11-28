from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import settings_dep
from app.schemas.greeting import Greeting
from app.services.greeting import build_greeting
from app.settings import Settings

router = APIRouter(tags=["greeting"])


@router.get("/", response_model=Greeting)
async def greet(settings: Annotated[Settings, Depends(settings_dep)]) -> Greeting:
    return build_greeting(settings.service_name)
