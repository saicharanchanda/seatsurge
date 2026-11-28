"""Request/response bodies. Passwords are SecretStr so they never appear in reprs or logs."""

import uuid
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, SecretStr, model_validator

from seatsurge_common.sessions import Role

# Argon2 cost is per call, not per byte, but cap length anyway: nobody needs more than 128 chars.
PASSWORD_MIN = 12
PASSWORD_MAX = 128


def _normalise_email(value: str) -> str:
    return value.strip().lower()


Email = Annotated[EmailStr, Field(max_length=254), AfterValidator(_normalise_email)]


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: SecretStr = Field(min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)

    @model_validator(mode="after")
    def password_is_not_the_email(self) -> "SignupRequest":
        if self.password.get_secret_value().strip().lower() == self.email:
            raise ValueError("Password must not be the same as the email address")
        return self


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    # No minimum here: a login with a short password is simply wrong, not a validation error.
    password: SecretStr = Field(min_length=1, max_length=PASSWORD_MAX)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    role: Role


class SessionResponse(BaseModel):
    """Returned by login and /me. The SPA keeps csrf_token in memory and sends it as X-CSRF-Token."""

    user: UserOut
    csrf_token: str


class MessageResponse(BaseModel):
    message: str
