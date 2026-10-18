from fastapi import FastAPI

from .config import get_settings

settings = get_settings()


app = FastAPI(title="Nexus Ingestor API")
