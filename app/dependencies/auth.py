import logging

from fastapi.security import HTTPBearer
from pydantic import BaseModel

logger = logging.getLogger("ingestor")
security = HTTPBearer()


class TokenData(BaseModel):
    user_id: str
    email: str | None = None
    role: str = "user"
    permissions: list = []


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
