import os
from pydantic import BaseModel

class Settings(BaseModel):
    PROJECT_NAME: str = "Sharpie Web API"
    SECRET_KEY: str = os.getenv("SECRET_KEY", "b3c9a2f6d4e8b0a1c5f9e7d2b4a6c8e0f1d3b5a7c9e2d4f6b8a0c2e4d6f8b0a")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days
    # Vercel Postgres provides POSTGRES_URL. Use POSTGRES_URL_NON_POOLING for sqlalchemy without connection pooling proxies if needed.
    DATABASE_URL: str = os.getenv("POSTGRES_URL", os.getenv("DATABASE_URL", "sqlite:///./sharpie.db"))

settings = Settings()
