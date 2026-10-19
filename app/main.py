from fastapi import FastAPI

from app.api.v1.auth import auth_router
from app.config import get_settings

settings = get_settings()


app = FastAPI(title="User api service")
app.include_router(auth_router)
